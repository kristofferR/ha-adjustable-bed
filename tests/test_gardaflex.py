"""Exercise the admitted Gardaflex route using the frozen outbound vectors."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.keeson import qualified
from custom_components.adjustable_bed.beds.keeson.gardaflex import GardaflexController
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import keeson_qualified as admission
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from tests.form_helpers import past_fitting_apps
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate
from tests.test_dynasty_base_a import ADDRESS, written
from tests.test_soflier import _advertise, _configure_client, _coordinator

BED_TYPE = const.BED_TYPE_GARDAFLEX
CONFIRMED_ADDRESS = const.CONF_GARDAFLEX_CONFIRMED_ADDRESS
OTHER_ADDRESS = "AA:BB:CC:DD:EE:01"
MOVES = {
    "back_up": bytes.fromhex("e5 fe 16 01 00 00 00 05"),
    "back_down": bytes.fromhex("e5 fe 16 02 00 00 00 04"),
    "legs_up": bytes.fromhex("e5 fe 16 04 00 00 00 02"),
    "legs_down": bytes.fromhex("e5 fe 16 08 00 00 00 fe"),
}
RELEASE = bytes.fromhex("e5 fe 16 00 00 00 00 06")
CLOCK = bytes.fromhex("e7 80 01 7e 0b 02 0d 0e 0f e2")
CLOCK_ROLLOVER = bytes.fromhex("e7 80 01 7e 00 1f 17 3b 3a 6e")


@pytest.fixture
def runtime(monkeypatch, hass, mock_coordinator_connected, mock_async_ble_device_from_address,
            mock_bleak_client):
    _advertise(monkeypatch, "bAsE-")
    monkeypatch.setattr(admission, "CLOCK_SETTLE_S", 0)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    return _coordinator(hass, bed_type=BED_TYPE), mock_bleak_client


def test_shared_name_and_uuid_never_select_gardaflex(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "base-demo"
    info.service_uuids = [const.KEESON_BASE_SERVICE_UUID]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert BED_TYPE not in (result.ambiguous_types or ())


@pytest.mark.parametrize("packet", [
    {"name": "smb-demo"},
    {"name": " base-demo"},
    {"name": "basedemo"},
    {"name": "base-demo", "age": 100},
    {"name": "base-demo", "packet_name": False},
    {"name": "base-demo", "raw_available": False},
    {"name": "base-demo", "connectable": False},
])
def test_admission_requires_fresh_base_name_in_packet(hass, monkeypatch, packet):
    _advertise(monkeypatch, **packet)
    with pytest.raises(BleakError, match="fresh Bluetooth name"):
        admission.RECEIVERS[BED_TYPE].require_candidate(hass, ADDRESS)


async def test_manual_setup_binds_confirmation_to_selected_address(
    hass, enable_custom_integrations, monkeypatch,
):
    from tests.form_helpers import finish_new_bed

    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    probe = AsyncMock(return_value={"type": "progress"})
    monkeypatch.setattr(flow, "async_step_setup_progress", probe)
    create = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)

    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Gardaflex app"})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    rejected = await flow.async_step_profile_questions({CONFIRMED_ADDRESS: OTHER_ADDRESS})
    assert rejected["errors"] == {CONFIRMED_ADDRESS: "gardaflex_address_confirmation"}
    probe.assert_not_awaited()

    result = await flow.async_step_profile_questions({CONFIRMED_ADDRESS: ADDRESS.lower()})
    await finish_new_bed(flow, result)
    probe.assert_awaited_once()
    receiver = admission.RECEIVERS[BED_TYPE]
    assert receiver.is_confirmed(flow._pending_entry, ADDRESS)
    assert not receiver.is_confirmed(flow._pending_entry, OTHER_ADDRESS)

    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_gardaflex_receiver"
    assert (await flow.async_step_retry_gardaflex_receiver({"action": "finish"}))["type"] == "form"
    create.assert_not_awaited()

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(
            connected=True, writable_count=1, qualified_keeson_receiver_valid=True,
        ),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "verify_connection"
    assert (await flow.async_step_verify_connection({}))["type"] == "create_entry"
    assert receiver.is_confirmed(create.await_args.kwargs["data"], ADDRESS)


@pytest.mark.parametrize("role", ["write", "dual"])
async def test_reconfigure_qualifies_receiver_without_writes(
    hass, enable_custom_integrations, monkeypatch, mock_bleak_client, role,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, version=5, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_LINAK},
    )
    entry.add_to_hass(hass)
    original = dict(entry.data)
    _advertise(monkeypatch, "base-confirmed")
    _configure_client(mock_bleak_client, role=role)
    freshness, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)),
    )
    manager = hass.config_entries.flow
    result = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    result = await past_fitting_apps(hass, result)
    result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: BED_TYPE})
    assert result["step_id"] == "profile_questions"
    result = await manager.async_configure(result["flow_id"], {CONFIRMED_ADDRESS: ADDRESS})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_confirm" if role == "write" else "migration_check_failed")
    assert entry.data == original
    manager.async_abort(result["flow_id"])
    assert establish.await_args.kwargs["use_services_cache"] is False
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("role,peer", [
    ("dual", ADDRESS), ("read", ADDRESS), ("missing", ADDRESS),
    ("duplicate-writer", ADDRESS), ("duplicate-receiver", ADDRESS),
    ("write", OTHER_ADDRESS),
])
async def test_runtime_refuses_unqualified_gatt_before_clock(runtime, role, peer):
    target, client = runtime
    _configure_client(client, role=role, address=peer)
    assert not await target.async_connect()
    client.write_gatt_char.assert_not_awaited()


async def test_runtime_refuses_confirmation_for_a_different_peer(
    hass, runtime, mock_establish_connection,
):
    target, client = runtime
    _configure_client(client)
    hass.config_entries.async_update_entry(
        target.entry, data={**target.entry.data, CONFIRMED_ADDRESS: OTHER_ADDRESS},
    )
    assert not await target.async_connect()
    mock_establish_connection.assert_not_awaited()


async def test_runtime_rejects_reroute_before_startup(runtime):
    target, client = runtime
    _configure_client(client)
    client._connected_scanner = SimpleNamespace(source="different-adapter")
    assert not await target.async_connect()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("response", [True, False])
async def test_outbound_frames_use_exact_role_and_one_shots_stay_one_shot(
    runtime, monkeypatch, response,
):
    target, client = runtime
    writer = _configure_client(client, role="write" if response else "write-without-response")
    monkeypatch.setattr(qualified.dt_util, "now", lambda: datetime(2026, 12, 2, 13, 14, 15))
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, GardaflexController)

    assert await target.async_connect()
    assert written(client) == [CLOCK]
    client.start_notify.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    assert controller.supports_clock_sync and controller.alarm_capability is None
    assert controller.memory_slot_count == 0
    assert not controller.supports_massage
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs"]
    assert [spec.name for spec in controller.controller_button_specs] == [
        "Flat", "Sleep assist", "Movie mode", "Zero gravity", "All massage on",
    ]

    for spec in controller.controller_button_specs:
        assert spec.hold is None
        await target.async_execute_controller_command(spec.press_fn)
    assert [frame.hex() for frame in written(client)[1:]] == [
        "e5fe1600000008fe", "e5fe160080000086", "e5fe1600400000c6",
        "e5fe1600100000f6", "e5fe160001000005",
    ]
    monkeypatch.setattr(qualified.dt_util, "now", lambda: datetime(2026, 1, 31, 23, 59, 58))
    await target.async_execute_controller_command(lambda ctrl: ctrl.sync_clock())
    assert written(client)[-1] == CLOCK_ROLLOVER

    with virtual_clock() as clock:
        writes = []

        async def write(_char, frame, *, response):
            writes.append((round(1000 * (clock.time() - start)), frame))

        client.write_gatt_char.side_effect = write
        for key, move in MOVES.items():
            start = clock.time()
            writes.clear()
            await target.async_execute_controller_command(
                lambda ctrl, control=key: ctrl.hold_control(control, 240),
            )
            assert writes == [(0, move), (100, move), (200, move), (240, RELEASE)]
    assert all(
        call.args[0] is writer and call.kwargs == {"response": response}
        for call in client.write_gatt_char.await_args_list
    )


@pytest.mark.parametrize("end", ["stop", "cancel", "replaced"])
async def test_stop_settles_submitted_move_then_releases_its_original_link(runtime, end):
    target, client = runtime
    _configure_client(client)
    assert await target.async_connect()
    client.write_gatt_char.reset_mock()
    submitted = asyncio.Event()
    finish = asyncio.Event()
    move = MOVES["back_up"]

    async def write(_char, frame, *, response):
        if frame == move:
            submitted.set()
            await finish.wait()

    client.write_gatt_char.side_effect = write
    replacement = Mock(is_connected=True, write_gatt_char=AsyncMock())
    async with asyncio.timeout(2):
        movement = asyncio.create_task(target.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("back_up", 550),
        ))
        await submitted.wait()
        if end == "cancel":
            movement.cancel()
            stopped = movement
        else:
            stopped = target.admit_stop_command()
            if end == "replaced":
                target._client = replacement
        await asyncio.sleep(0)
        assert written(client) == [move]
        assert not stopped.done()
        finish.set()
        if end == "replaced":
            with pytest.raises(BedNotConnectedError):
                await stopped
            await asyncio.gather(movement, return_exceptions=True)
        elif end == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await stopped
        else:
            await stopped
            await movement
    assert written(client) == ([move] if end == "replaced" else [move, RELEASE])
    replacement.write_gatt_char.assert_not_awaited()


async def test_only_a_submitted_hold_or_an_independent_stop_sends_zero(runtime):
    target, client = runtime
    _configure_client(client)
    assert await target.async_connect()
    client.write_gatt_char.reset_mock()
    controller = target.controller
    assert isinstance(controller, GardaflexController)
    entered = asyncio.Event()

    async def move(ctrl):
        entered.set()
        await ctrl.hold_control("back_up", 500)

    async with asyncio.timeout(2), controller._ble_lock:
        movement = asyncio.create_task(target.async_execute_controller_command(move))
        await entered.wait()
        await target.admit_stop_command()
        await movement
    client.write_gatt_char.assert_not_awaited()

    await target.async_stop_command()
    assert written(client) == [RELEASE]


@pytest.mark.parametrize("end", ["lease", "caller"])
async def test_queued_move_checks_admission_when_write_lane_opens(runtime, monkeypatch, end):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    controller = coordinator.controller
    client.write_gatt_char.reset_mock()
    waiting = asyncio.Event()
    write = controller._write

    async def wait_for_lane(*args, **kwargs):
        waiting.set()
        await write(*args, **kwargs)

    monkeypatch.setattr(controller, "_write", wait_for_lane)
    scheduler = coordinator.command_scheduler
    expire = scheduler._on_lease_deadline

    def expire_later(record):
        asyncio.get_running_loop().call_later(0.030, expire, record)

    monkeypatch.setattr(scheduler, "_on_lease_deadline", expire_later)
    with virtual_clock():
        async with controller._ble_lock:
            movement = asyncio.create_task(
                coordinator.async_execute_controller_command(
                    lambda ctrl: ctrl.hold_control("back_up", 500),
                    kind=CommandKind.HOLD,
                    lease=HoldLease("test", 1, "back_up", 0.150),
                )
            )
            await waiting.wait()
            if end == "lease":
                await asyncio.sleep(0.160)
        if end == "caller":
            movement.cancel()
            with pytest.raises(asyncio.CancelledError):
                await movement
        else:
            await movement

    coordinator._cancel_disconnect_timer()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("end", ["stop", "lease"])
async def test_bluez_does_not_retry_motion_after_hold_ends(runtime, end):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
    from dbus_fast import Message, MessageType

    coordinator, client = runtime
    writer = _configure_client(client)
    assert await coordinator.async_connect()
    writer.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002", {})
    backend = client._backend = Mock(spec=BleakClientBlueZDBus, is_connected=True)
    attempted = asyncio.Event()
    settle = asyncio.Event()
    writes = []

    async def request(message):
        writes.append(message.body[0])
        if len(writes) == 1:
            attempted.set()
            await settle.wait()
            return Message(
                message_type=MessageType.ERROR,
                reply_serial=1,
                error_name=BLUEZ_ERROR_IN_PROGRESS,
            )
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    backend._bus = SimpleNamespace(call=AsyncMock(side_effect=request))

    async def native_write(characteristic, data, *, response):
        await BleakClientBlueZDBus.write_gatt_char(backend, characteristic, data, response)

    client.write_gatt_char.side_effect = native_write
    with virtual_clock():
        movement = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 600),
                kind=CommandKind.HOLD,
                lease=HoldLease("test", 1, "back_up", 0.150),
            )
        )
        await attempted.wait()
        await asyncio.sleep(0.050 if end == "stop" else 0.160)
        stop = coordinator.admit_stop_command() if end == "stop" else None
        assert writes == [MOVES["back_up"]]
        settle.set()
        await movement
        if stop is not None:
            await stop

    coordinator._cancel_disconnect_timer()
    assert writes == [MOVES["back_up"], RELEASE]
