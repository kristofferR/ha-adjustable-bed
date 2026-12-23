"""OCTO-Intelligent Home (com.ute.octo 1.1.3) on Octo Star2 receivers."""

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
from tests.swiss_sense_vectors import (
    DISCONNECT_ALERT,
    FIRMWARE_VERSION,
    OCTO_INTELLIGENT_HOME,
)
from tests.test_config_flow import _PatchGate
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_OCTO_INTELLIGENT_HOME
AA5C = const.OCTO_STAR2_SERVICE_UUID
FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE = "00005a55-0000-1000-8000-00805f9b34fb"
SECOND = "000033f2-0000-1000-8000-00805f9b34fb"
NOTIFY = "00005a33-0000-1000-8000-00805f9b34fb"
FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
ALERT = "00002a06-0000-1000-8000-00805f9b34fb"
FRAMES = {name: bytes.fromhex(frame) for name, frame in OCTO_INTELLIGENT_HOME.items()}


def test_codec_reproduces_all_reachable_frames():
    assert {key.name.lower(): key_frame(key) for key in Key} == FRAMES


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
        ("XTC-1", [], const.BED_TYPE_SWISS_SENSE, True),
        # Standard OCTO receiver under the same chip name, and unrelated names.
        ("DA1458x", [FFE0], const.BED_TYPE_OCTO, False),
        ("Bedroom", [AA5C], const.BED_TYPE_OCTO, False),
    ],
)
def test_only_a_new_bed_is_offered_the_app(sighting, name, uuids, lead, offered):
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


def _client(layout="swiss_sense", *, firmware_bytes: bytes | None = None):
    raw_fw = bytes.fromhex(FIRMWARE_VERSION[0]) if firmware_bytes is None else firmware_bytes
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(wire_inputs.layouts()[layout]),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(return_value=bytearray(raw_fw)),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.mark.parametrize("advertised", [("DA1458x", (AA5C,)), ("XTC-1", ())])
async def test_discovery_offers_octo_intelligent_home_and_saves_defaults(
    hass, enable_custom_integrations, sighting, advertised
):
    name, uuids = advertised
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch(
            "bleak_retry_connector.establish_connection",
            AsyncMock(side_effect=lambda *a, **k: _client()),
        ),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting(name, *uuids)
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        labels = select_options(result, "bed_type_choice")
        assert labels[BED] == "OCTO-Intelligent Home"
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
    assert data[const.CONF_MOTOR_PULSE_COUNT] == 10


async def test_every_key_is_an_entity():
    drive = await entity_sends(scenario("octo_intelligent_home"))
    assert not drive.failures
    sent = {}
    for send in drive.sends:
        sent.setdefault(send.source, set()).add((send.char, send.payload))
    for motor in ("back", "legs", "back_legs"):
        for action, way in (("open", "up"), ("close", "down")):
            assert sent.pop(f"cover:{motor}:{action}") == {(WRITE, FRAMES[f"{motor}_{way}"])}
    assert sent.pop("button:toggle_light:press") == {(WRITE, FRAMES["light"])}
    assert all(payloads == {(WRITE, FRAMES["light"])} for payloads in sent.values())


@pytest.fixture
async def link(hass):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Bed",
            const.CONF_BED_TYPE: BED,
            const.CONF_MOTOR_COUNT: 2,
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    coordinator = AdjustableBedCoordinator(hass, entry)

    async def connect(client):
        coordinator._client = client
        coordinator._controller = await create_controller(coordinator, BED, None, client)
        await coordinator._controller.async_on_connect(
            SimpleNamespace(
                client=client,
                is_current=lambda: coordinator.client is client,
                async_start_notify=coordinator.async_start_notify,
            )
        )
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
async def test_a_held_motor_refreshes_at_100ms_and_ends_without_stop_frame(link, end):
    client = _client("swiss_sense:alert")
    coordinator = await link(client)
    lease = HoldLease(owner="card", generation=1, action="up", duration_s=1)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.move_back_up(), kind=CommandKind.HOLD, lease=lease
            )
        )
        await asyncio.sleep(0.25)
        if end == "stop":
            await coordinator.async_stop_command()
        elif end == "disconnect":
            await coordinator.async_disconnect(serialize_with_commands=True)
        else:
            await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(1)
    # 0, 100 and 200 ms, each to both control characteristics in discovery order.
    refreshes = [(WRITE, FRAMES["back_up"]), (SECOND, FRAMES["back_up"])] * 3
    alert = [(ALERT, bytes.fromhex(DISCONNECT_ALERT))] if end == "disconnect" else []
    assert _writes(client) == refreshes + alert
    assert client.disconnect.await_count == (end == "disconnect")


async def test_light_is_single_shot_tap_only(link, hass):
    client = _client("swiss_sense:alert")
    coordinator = await link(client)
    ctrl = coordinator.controller
    assert ctrl is not None
    assert ctrl.held_control_options == ()
    assert ctrl.standard_button_hold_spec("toggle_light") is None
    with pytest.raises(ServiceValidationError):
        await ctrl.hold_control("light", 1000)

    await ctrl.lights_toggle()
    assert _writes(client) == [(WRITE, FRAMES["light"]), (SECOND, FRAMES["light"])]

    children = {}
    for side, address in (("left", ADDRESS), ("right", "AA:BB:CC:DD:EE:01")):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={CONF_ADDRESS: address, CONF_NAME: side, const.CONF_BED_TYPE: BED},
        )
        children[side] = AdjustableBedCoordinator(hass, entry)
        child_client = children[side]._client = _client()
        children[side]._controller = await create_controller(
            children[side], BED, None, child_client
        )
    pair_entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=build_pair_entry_data(
            children["left"].entry.data, children["right"].entry.data, name="Pair"
        ),
    )
    pair = PairedBedCoordinator(
        hass, pair_entry, children, connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT
    )
    light = next(item for item in BUTTON_DESCRIPTIONS if item.key == "toggle_light")
    assert "held_control" not in PairedBedCombinedButton(pair, light).extra_state_attributes
    for child in children.values():
        await close(child)


async def test_firmware_is_read_before_notify_and_cleared_on_disconnect(link):
    events: list[tuple[str, str]] = []
    client = _client(firmware_bytes=bytes.fromhex(FIRMWARE_VERSION[0]) + b"\x00\x00")

    async def read_char(char):
        events.append(("read", char.uuid))
        return bytearray(bytes.fromhex(FIRMWARE_VERSION[0]) + b"\x00\x00")

    async def notify_char(char, _cb):
        events.append(("notify", char.uuid))

    client.read_gatt_char.side_effect = read_char
    client.start_notify.side_effect = notify_char

    coordinator = await link(client)
    assert events == [("read", FIRMWARE), ("notify", NOTIFY)]
    assert coordinator.controller is not None
    assert coordinator.controller.protocol_diagnostics == {"firmware": FIRMWARE_VERSION[1]}

    coordinator.controller.on_disconnect()
    assert coordinator.controller.protocol_diagnostics == {}


@pytest.mark.parametrize(
    "setup_client",
    [
        lambda: _client("swiss_sense:alert"),
        lambda: _client(firmware_bytes=b"\x00\x00"),
        lambda: _client_with_read_error(BleakError("unreadable")),
        lambda: _client_with_read_error(TimeoutError("timed out")),
        lambda: _client_with_read_error(OSError("io error")),
    ],
)
async def test_missing_empty_or_unreadable_firmware_does_not_fail_connect(link, setup_client):
    client = setup_client()
    coordinator = await link(client)
    assert coordinator.controller is not None
    assert coordinator.controller.protocol_diagnostics == {}
    await coordinator.controller.lights_toggle()
    assert client.write_gatt_char.await_count >= 1


def _client_with_read_error(exc: Exception):
    client = _client()
    client.read_gatt_char.side_effect = exc
    return client


async def test_firmware_read_aborts_if_session_becomes_stale(hass):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED},
    )
    coordinator = AdjustableBedCoordinator(hass, entry)
    try:
        client = _client()
        coordinator._client = client
        controller = await create_controller(coordinator, BED, None, client)
        current = True

        async def read_then_drop(_char):
            nonlocal current
            current = False
            return bytearray(bytes.fromhex(FIRMWARE_VERSION[0]))

        client.read_gatt_char.side_effect = read_then_drop
        with pytest.raises(BedNotConnectedError):
            await controller.async_on_connect(
                SimpleNamespace(
                    client=client,
                    is_current=lambda: current,
                    async_start_notify=coordinator.async_start_notify,
                )
            )
        assert controller.protocol_diagnostics == {}
        assert client.start_notify.await_count == 0
    finally:
        await close(coordinator)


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
    snapshot = wire_store.load(family="swiss_sense")
    chars = snapshot["chars"]
    cases = snapshot["scenarios"]
    for sid in ("octo_intelligent_home", "octo_intelligent_home:alert"):
        wire_store.require_full(cases[sid])
    cmds = cases["octo_intelligent_home"]["commands"]
    assert [(chars[op[1]], op[2]) for op in cmds["connect"]["writes"]] == [
        (FIRMWARE, "read"),
        (NOTIFY, "notify"),
    ]
    assert "hold_light" not in cmds
    assert cmds["lights_toggle"]["writes"] == [
        [0, "00005a55", True, OCTO_INTELLIGENT_HOME["light"], 1, 0]
    ]
    assert cases["octo_intelligent_home:alert"]["commands"]["disconnect"]["writes"] == [
        [0, ALERT, False, DISCONNECT_ALERT, 1, 0]
    ]
