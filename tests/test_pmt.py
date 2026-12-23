"""PMT (SMART CONTROL) 1.0.4 (4) recliner layouts over the Octo Star2 receiver protocol."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, PairedBedCombinedButton
from custom_components.adjustable_bed.codec.octo_star2 import Key, key_frame
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.config_flow import _configure_questions
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import pmt as app
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete, form_fields, options_of, select_options, suggested
from tests.hold_lease_wire import virtual_clock
from tests.swiss_sense_vectors import DISCONNECT_ALERT, PMT
from tests.test_config_flow import _PatchGate
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_PMT
AA5C = const.OCTO_STAR2_SERVICE_UUID
FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE = "00005a55-0000-1000-8000-00805f9b34fb"
SECOND = "000033f2-0000-1000-8000-00805f9b34fb"
ALERT = "00002a06-0000-1000-8000-00805f9b34fb"
FRAMES = {name: bytes.fromhex(frame) for name, frame in PMT.items()}


def test_codec_reproduces_all_frozen_pmt_frames():
    encoded = {
        "backrest_up": key_frame(Key.BACK_UP),
        "backrest_down": key_frame(Key.BACK_DOWN),
        "footrest_retract": key_frame(Key.LEGS_UP),
        "footrest_extend": key_frame(Key.LEGS_DOWN),
        "combined_upright": key_frame(Key.BACK_LEGS_UP),
        "combined_recline": key_frame(Key.BACK_LEGS_DOWN),
        "light_toggle": key_frame(Key.LIGHT),
    }
    assert encoded == FRAMES


def test_traits_mark_pmt_as_seat_without_position_estimates():
    traits = bed_traits(BED)
    assert traits.kind is DeviceKind.SEAT
    assert traits.cancellation_only_stop is True
    assert traits.single_address_native_both is False
    assert traits.allow_position_estimates is False


@pytest.fixture
def sighting(mock_bluetooth_service_info):
    def advertise(name, *uuids):
        info = mock_bluetooth_service_info
        info.name = info.device.name = info.advertisement.local_name = name
        info.address = info.device.address = ADDRESS
        info.service_uuids = list(uuids)
        return info

    return advertise


@pytest.mark.parametrize(
    ("name", "uuids", "lead", "offered"),
    [
        ("DA1458x", [AA5C], const.BED_TYPE_OCTO, True),
        ("My xTc chair", [AA5C], const.BED_TYPE_OCTO, True),
        ("DA1458x", [], const.BED_TYPE_OCTO, True),
        ("XTC-1", [], const.BED_TYPE_SWISS_SENSE, True),
        # Octo's standard receiver under the same chip name, and unrelated names.
        ("DA1458x", [FFE0], const.BED_TYPE_OCTO, False),
        ("Living room", [AA5C], const.BED_TYPE_OCTO, False),
    ],
)
def test_only_a_new_device_is_offered_pmt(sighting, name, uuids, lead, offered):
    info = sighting(name, *uuids)
    found = detect_new_bed(info)
    assert found.bed_type == lead
    assert (BED in {found.bed_type, *(found.ambiguous_types or ())}) is offered
    if offered:
        assert found.confidence <= 0.5
    configured = detect_bed_type_detailed(info)
    assert BED not in {configured.bed_type, *(configured.ambiguous_types or ())}


@pytest.mark.parametrize("bed_type", [const.BED_TYPE_OCTO, BED])
def test_a_configured_device_is_not_asked_to_change(sighting, bed_type):
    assert recommend_profile({const.CONF_BED_TYPE: bed_type}, sighting("DA1458x", AA5C), {}) is None


def _client(layout="pmt"):
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(wire_inputs.layouts()[layout]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(side_effect=BleakError("not offered")),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.mark.parametrize(("layout", "expected_motors"), [("6", 2), ("4", 2), ("2", 1)])
async def test_discovery_offers_pmt_and_saves_selected_layout(
    hass, enable_custom_integrations, sighting, layout, expected_motors
):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting("DA1458x", AA5C)
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        labels = select_options(result, "bed_type_choice")
        assert labels[BED] == "PMT (SMART CONTROL) app"
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
        assert result["step_id"] == "bluetooth_confirm"
        result = await flow.async_configure(result["flow_id"], {const.CONF_BED_TYPE: BED})
        assert result["step_id"] == "profile_questions"
        fields = form_fields(result["data_schema"])
        assert options_of(fields[const.CONF_PRODUCT_TYPE]) == list(app.LAYOUTS)
        assert suggested(result, const.CONF_PRODUCT_TYPE) == app.DEFAULT_LAYOUT
        result = await flow.async_configure(result["flow_id"], {const.CONF_PRODUCT_TYPE: layout})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                result = await complete(hass, result)
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED
    assert data[const.CONF_PRODUCT_TYPE] == layout
    assert data[const.CONF_MOTOR_COUNT] == expected_motors
    assert data[const.CONF_HAS_MASSAGE] is False
    assert data[const.CONF_MOTOR_PULSE_COUNT] == 17


@pytest.mark.parametrize(
    ("sid", "expected_covers"),
    [
        (
            "pmt",
            {
                "cover:back:open": FRAMES["backrest_up"],
                "cover:back:close": FRAMES["backrest_down"],
                "cover:legs:open": FRAMES["footrest_extend"],
                "cover:legs:close": FRAMES["footrest_retract"],
                "cover:back_legs:open": FRAMES["combined_upright"],
                "cover:back_legs:close": FRAMES["combined_recline"],
            },
        ),
        (
            "pmt:4",
            {
                "cover:back:open": FRAMES["backrest_up"],
                "cover:back:close": FRAMES["backrest_down"],
                "cover:legs:open": FRAMES["footrest_extend"],
                "cover:legs:close": FRAMES["footrest_retract"],
            },
        ),
        (
            "pmt:2",
            {
                "cover:back_legs:open": FRAMES["combined_upright"],
                "cover:back_legs:close": FRAMES["combined_recline"],
            },
        ),
    ],
)
async def test_every_layout_exposes_only_its_own_controls(sid, expected_covers):
    drive = await entity_sends(scenario(sid))
    assert not drive.failures
    sent: dict[str, set[tuple[str, bytes]]] = {}
    for send in drive.sends:
        sent.setdefault(send.source, set()).add((send.char, send.payload))
    for source, frame in expected_covers.items():
        assert sent.pop(source) == {(WRITE, frame)}
    assert not any(source.startswith("cover:") for source in sent)
    assert sent.pop("button:toggle_light:press") == {(WRITE, FRAMES["light_toggle"])}
    # An estimated light entity only toggles; no other frame is sent.
    assert all(payloads == {(WRITE, FRAMES["light_toggle"])} for payloads in sent.values())


@pytest.fixture
async def link(hass):
    coordinators: list[AdjustableBedCoordinator] = []

    async def connect(client, layout="6"):
        entry = MockConfigEntry(domain=const.DOMAIN, data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Recliner", const.CONF_BED_TYPE: BED,
            const.CONF_PRODUCT_TYPE: layout,
            const.CONF_MOTOR_COUNT: app.LAYOUTS[layout].motor_count,
            const.CONF_DISABLE_ANGLE_SENSING: True,
        })
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinators.append(coordinator)
        coordinator._client = client
        coordinator._controller = await create_controller(coordinator, BED, None, client)
        await coordinator._controller.async_on_connect(SimpleNamespace(
            client=client, is_current=lambda: coordinator.client is client,
            async_start_notify=coordinator.async_start_notify,
        ))
        coordinator._link_ready = True
        client.write_gatt_char.reset_mock()
        return coordinator

    try:
        yield connect
    finally:
        for coordinator in coordinators:
            await close(coordinator)


def _writes(client):
    return [(call.args[0].uuid, call.args[1]) for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("end", ["release", "stop", "disconnect"])
async def test_a_held_key_ends_with_its_refresh(link, end):
    client = _client("pmt:alert")
    coordinator = await link(client)
    lease = HoldLease(owner="card", generation=1, action="up", duration_s=1)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.move_back_up(), kind=CommandKind.HOLD, lease=lease,
        ))
        await asyncio.sleep(0.15)
        if end == "stop":
            await coordinator.async_stop_command()
        elif end == "disconnect":
            await coordinator.async_disconnect(serialize_with_commands=True)
        else:
            await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(1)
    # 0, 60 and 120 ms, each to both control characteristics in discovery order.
    refreshes = [(WRITE, FRAMES["backrest_up"]), (SECOND, FRAMES["backrest_up"])] * 3
    alert = [(ALERT, bytes.fromhex(DISCONNECT_ALERT))] if end == "disconnect" else []
    assert _writes(client) == refreshes + alert
    assert client.disconnect.await_count == (end == "disconnect")


async def test_light_is_single_shot_tap_without_hold(link):
    client = _client()
    coordinator = await link(client)
    controller = coordinator.controller
    assert controller.held_control_options == ()
    assert controller.standard_button_hold_spec("toggle_light") is None
    await controller.lights_toggle()
    assert _writes(client) == [(WRITE, FRAMES["light_toggle"])]
    with pytest.raises(ServiceValidationError):
        await controller.hold_control("light", 1000)


async def test_two_button_layout_rejects_individual_motors(link):
    client = _client()
    coordinator = await link(client, layout="2")
    controller = coordinator.controller
    with pytest.raises(ServiceValidationError):
        await controller.move_back_up()
    with pytest.raises(ServiceValidationError):
        await controller.move_legs_down()
    assert _writes(client) == []


async def test_unknown_layout_is_rejected_at_build(hass):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Recliner", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: "invalid",
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    try:
        with pytest.raises(ServiceValidationError):
            await create_controller(coordinator, BED, None, _client())
    finally:
        await close(coordinator)


async def test_pair_combined_light_publishes_no_hold_attributes(hass):
    children = {}
    for side, address in (("left", ADDRESS), ("right", "AA:BB:CC:DD:EE:01")):
        entry = MockConfigEntry(domain=const.DOMAIN, data={
            CONF_ADDRESS: address, CONF_NAME: side, const.CONF_BED_TYPE: BED,
            const.CONF_PRODUCT_TYPE: "6",
        })
        children[side] = AdjustableBedCoordinator(hass, entry)
        client = children[side]._client = _client()
        children[side]._controller = await create_controller(children[side], BED, None, client)
    entry = MockConfigEntry(domain=const.DOMAIN, data=build_pair_entry_data(
        children["left"].entry.data, children["right"].entry.data, name="Pair"
    ))
    pair = PairedBedCoordinator(
        hass, entry, children, connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT
    )
    light = next(item for item in BUTTON_DESCRIPTIONS if item.key == "toggle_light")
    attributes = PairedBedCombinedButton(pair, light).extra_state_attributes
    assert "held_control" not in attributes and "tap_before_hold" not in attributes
    for child in children.values():
        await close(child)


def test_configure_leaves_pmt_layout_to_reconfigure():
    assert _configure_questions({const.CONF_BED_TYPE: BED, const.CONF_PRODUCT_TYPE: "6"}, BED) is None


async def test_configure_saves_when_pmt_entry_has_no_saved_layout(
    hass, enable_custom_integrations
):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Recliner", const.CONF_BED_TYPE: BED,
        const.CONF_MOTOR_COUNT: 2, const.CONF_HAS_MASSAGE: False,
        const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_MOTOR_PULSE_COUNT: 17,
    })
    entry.add_to_hass(hass)
    with patch.object(hass.config_entries, "async_reload", AsyncMock(return_value=True)):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        if result["type"] is FlowResultType.MENU:
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "settings"}
            )
        assert result["type"] is FlowResultType.FORM
        assert const.CONF_PRODUCT_TYPE not in form_fields(result["data_schema"])
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {const.CONF_MOTOR_PULSE_COUNT: 20}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[const.CONF_MOTOR_PULSE_COUNT] == 20
    assert entry.data[const.CONF_MOTOR_COUNT] == 2


@pytest.mark.parametrize("error", [BleakError("busy"), TimeoutError()])
async def test_keys_work_without_the_reply_subscription(link, error):
    client = _client()
    client.start_notify.side_effect = error
    coordinator = await link(client)
    await coordinator.controller.lights_toggle()
    assert _writes(client) == [(WRITE, FRAMES["light_toggle"])]


async def test_a_device_without_the_control_service_is_refused(link):
    with pytest.raises(BedNotConnectedError):
        await link(_client("cheers_z_series"))


def test_the_snapshot_is_complete():
    cases = wire_store.load(family=BED)["scenarios"]
    for case in cases.values():
        wire_store.require_full(case)
    assert cases["pmt:alert"]["commands"]["disconnect"]["writes"] == [
        [0, ALERT, False, DISCONNECT_ALERT, 1, 0]
    ]
