"""The Spirit Adaptix and Swiss Sense apps on the receiver Octo Star2 also drives."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.octo.controller import OctoStar2Controller
from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, PairedBedCombinedButton
from custom_components.adjustable_bed.codec.octo_star2 import Key, key_frame
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete, select_options
from tests.hold_lease_wire import virtual_clock
from tests.swiss_sense_vectors import DISCONNECT_ALERT, SPIRIT_ADAPTIX, SWISS_SENSE
from tests.test_config_flow import _PatchGate
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_SWISS_SENSE
AA5C = const.OCTO_STAR2_SERVICE_UUID
FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE = "00005a55-0000-1000-8000-00805f9b34fb"
SECOND = "000033f2-0000-1000-8000-00805f9b34fb"
ALERT = "00002a06-0000-1000-8000-00805f9b34fb"
FRAMES = {name: bytes.fromhex(frame) for name, frame in SWISS_SENSE.items()}


@pytest.mark.parametrize("app", [SPIRIT_ADAPTIX, SWISS_SENSE])
def test_codec_reproduces_both_apps(app):
    assert {key.name.lower(): key_frame(key) for key in Key} == {
        name: bytes.fromhex(frame) for name, frame in app.items()
    }


def test_star2_sends_the_same_motor_frames():
    star2 = OctoStar2Controller
    assert [frame for name, frame in FRAMES.items() if name != "light"] == [
        star2.CMD_HEAD_UP, star2.CMD_HEAD_DOWN, star2.CMD_FEET_UP, star2.CMD_FEET_DOWN,
        star2.CMD_BOTH_UP, star2.CMD_BOTH_DOWN,
    ]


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
        ("My xTc bed", [AA5C], const.BED_TYPE_OCTO, True),
        ("DA1458x", [], const.BED_TYPE_OCTO, True),
        ("XTC-1", [], BED, True),
        # Octo's standard receiver under the same chip name, and unrelated names.
        ("DA1458x", [FFE0], const.BED_TYPE_OCTO, False),
        ("Bedroom", [AA5C], const.BED_TYPE_OCTO, False),
    ],
)
def test_only_a_new_bed_is_offered_the_apps(sighting, name, uuids, lead, offered):
    info = sighting(name, *uuids)
    found = detect_new_bed(info)
    assert found.bed_type == lead
    assert (BED in {found.bed_type, *(found.ambiguous_types or ())}) is offered
    if offered:
        assert found.confidence <= 0.5
    configured = detect_bed_type_detailed(info)
    assert BED not in {configured.bed_type, *(configured.ambiguous_types or ())}


@pytest.mark.parametrize("bed_type", [const.BED_TYPE_OCTO, BED])
def test_a_configured_bed_is_not_asked_to_change(sighting, bed_type):
    assert recommend_profile({const.CONF_BED_TYPE: bed_type}, sighting("DA1458x", AA5C), {}) is None


def _client(layout="swiss_sense"):
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(wire_inputs.layouts()[layout]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(side_effect=BleakError("not offered")),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


async def test_discovery_offers_the_apps_beside_octo_and_saves_the_choice(
    hass, enable_custom_integrations, sighting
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
        assert labels[BED] == "Spirit Adaptix / Swiss Sense app"
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                result = await complete(hass, result)
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED
    assert data[const.CONF_MOTOR_COUNT] == 2 and data[const.CONF_HAS_MASSAGE] is False
    assert data[const.CONF_MOTOR_PULSE_COUNT] == 17


async def test_every_key_is_an_entity():
    drive = await entity_sends(scenario("swiss_sense"))
    assert not drive.failures
    sent = {}
    for send in drive.sends:
        sent.setdefault(send.source, set()).add((send.char, send.payload))
    for motor in ("back", "legs", "back_legs"):
        for action, way in (("open", "up"), ("close", "down")):
            assert sent.pop(f"cover:{motor}:{action}") == {(WRITE, FRAMES[f"{motor}_{way}"])}
    assert sent.pop("button:toggle_light:press") == {(WRITE, FRAMES["light"])}
    # An estimated light entity only toggles; no source sends any other frame.
    assert all(payloads == {(WRITE, FRAMES["light"])} for payloads in sent.values())


@pytest.fixture
async def link(hass):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_MOTOR_COUNT: 2, const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)

    async def connect(client):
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
        await close(coordinator)


def _writes(client):
    return [(call.args[0].uuid, call.args[1]) for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("end", ["release", "stop", "disconnect"])
async def test_a_held_key_ends_with_its_refresh(link, end):
    client = _client("swiss_sense:alert")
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
    refreshes = [(WRITE, FRAMES["back_up"]), (SECOND, FRAMES["back_up"])] * 3
    alert = [(ALERT, bytes.fromhex(DISCONNECT_ALERT))] if end == "disconnect" else []
    assert _writes(client) == refreshes + alert
    assert client.disconnect.await_count == (end == "disconnect")


async def test_a_held_light_key_refreshes_until_released(link):
    client = _client()
    coordinator = await link(client)
    lease = HoldLease(owner="card", generation=1, action="light", duration_s=1)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("light", 1000), kind=CommandKind.HOLD, lease=lease,
        ))
        await asyncio.sleep(0.15)
        await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(1)
    assert _writes(client) == [(WRITE, FRAMES["light"])] * 3


async def test_a_tap_on_a_pairs_combined_light_still_toggles_it(hass):
    children = {}
    for side, address in (("left", ADDRESS), ("right", "AA:BB:CC:DD:EE:01")):
        entry = MockConfigEntry(domain=const.DOMAIN, data={
            CONF_ADDRESS: address, CONF_NAME: side, const.CONF_BED_TYPE: BED,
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
    # The card presses the button for a tap only when the hold says so.
    assert attributes["held_control"] == "light" and attributes["tap_before_hold"] is True
    for child in children.values():
        await close(child)


async def test_keys_work_without_the_reply_subscription(link):
    client = _client()
    client.start_notify.side_effect = BleakError("busy")
    coordinator = await link(client)
    await coordinator.controller.lights_toggle()
    assert _writes(client) == [(WRITE, FRAMES["light"])]


async def test_a_bed_without_the_control_service_is_refused(link):
    with pytest.raises(BedNotConnectedError):
        await link(_client("cheers_z_series"))


def test_the_snapshot_is_complete():
    cases = wire_store.load(family=BED)["scenarios"]
    for case in cases.values():
        wire_store.require_full(case)
    assert cases["swiss_sense:alert"]["commands"]["disconnect"]["writes"] == [
        [0, ALERT, False, DISCONNECT_ALERT, 1, 0]
    ]
