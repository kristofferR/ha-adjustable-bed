"""Replay Tempur China 2.0.3 (9) on its qualified Bluetooth route."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
from bleak.backends.device import BLEDevice
from bleak.exc import BleakDBusError
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast import Message, MessageType
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, coordinator_connection
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.keeson import qualified
from custom_components.adjustable_bed.beds.keeson.tempur_china import TempurChinaController
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import (
    BedCommandFailedError,
    BedCommandTimedOutError,
    BedNotConnectedError,
)
from custom_components.adjustable_bed.number import _position_number_specs
from custom_components.adjustable_bed.profiles import tempur_china as app
from custom_components.adjustable_bed.profiles.keeson_qualified import TEMPUR_CHINA_RECEIVER
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.services import async_register_services
from tests.error_helpers import raises_key
from tests.form_helpers import finish_new_bed, past_fitting_apps
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate
from tests.test_dynasty_base_a import ADDRESS, gatt, written
from tests.test_langjue import register_bed_device

STARTUP_CLOCK_DELAY_S = app.CLOCK_STARTUP_DELAY_S
BED_TYPE = const.BED_TYPE_TEMPUR_CHINA
CONFIRMED_ADDRESS = const.CONF_TEMPUR_CHINA_CONFIRMED_ADDRESS
OTHER_ADDRESS = "AA:BB:CC:DD:EE:01"
MOVES = {
    "back_up": bytes.fromhex("e5 fe 16 01 00 00 00 05"),
    "back_down": bytes.fromhex("e5 fe 16 02 00 00 00 04"),
    "legs_up": bytes.fromhex("e5 fe 16 04 00 00 00 02"),
    "legs_down": bytes.fromhex("e5 fe 16 08 00 00 00 fe"),
}
BUTTONS = {
    "preset_flat": bytes.fromhex("e5 fe 16 00 00 00 08 fe"),
    "preset_zero_g": bytes.fromhex("e5 fe 16 00 10 00 00 f6"),
    "preset_tv": bytes.fromhex("e5 fe 16 00 40 00 00 c6"),
    "preset_spa": bytes.fromhex("e5 fe 16 00 00 00 40 c6"),
    "preset_anti_snore": bytes.fromhex("e5 fe 16 00 80 00 00 86"),
    "head_massage": bytes.fromhex("e5 fe 16 00 08 00 00 fe"),
    "foot_massage": bytes.fromhex("e5 fe 16 00 04 00 00 02"),
    "massage_timer": bytes.fromhex("e5 fe 16 00 02 00 00 04"),
    "under_bed_light": bytes.fromhex("e5 fe 16 00 00 02 00 04"),
}
MEMORY = bytes.fromhex("e5 fe 16 00 00 01 00 05")
RELEASE = bytes.fromhex("04 02 00 00 00 00 00")
CLOCKS = (
    (datetime(2026, 12, 2, 7, 10, 25), bytes.fromhex("e7 80 01 7e 0b 02 07 0a 19 e2")),
    (datetime(2025, 1, 31, 23, 59, 58), bytes.fromhex("e7 80 01 7d 00 1f 17 3b 3a 6f")),
)


def test_alarm_table_vectors():
    # The four sealed alarm cases, after the app has translated and selected its records.
    rows = [
        ([], "ed 80 03 00 00 00 00 00 00 00 00 00 00 00 00 8f"),
        (["07 1e aa 12"], "ed 80 03 07 1e aa 12 00 00 00 00 00 00 00 00 ae"),
        (["06 00 7f 10", "00 00 00 00", "17 3b c1 30"], "ed 80 03 06 00 7f 10 00 00 00 00 17 3b c1 30 b7"),
        (["08 05 81 32"], "ed 80 03 08 05 81 32 00 00 00 00 00 00 00 00 cf"),
    ]
    for records, frame in rows:
        assert codec.alarm_table(3, bytes.fromhex(" ".join(records))) == bytes.fromhex(frame)


@pytest.mark.parametrize(("name", "accepted"), [
    ("BASE-I", True), ("demo-base-ii", True), ("preBASe-i7", True),
    ("BASE I", False), ("BASE-L", False), ("", False), (None, False),
])
def test_app_listing_rule_does_not_auto_select_profile(name, accepted, mock_bluetooth_service_info):
    assert app.matches_device_name(name) is accepted
    info = mock_bluetooth_service_info
    info.name = info.device.name = name or ""
    info.service_uuids = [const.KEESON_BASE_SERVICE_UUID]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert BED_TYPE not in (result.ambiguous_types or ())


def _advertise(monkeypatch, *, age=0, name="Room bAsE-i5"):
    info = BluetoothServiceInfoBleak(
        address=ADDRESS, connectable=True, device=BLEDevice(ADDRESS, name, {"source": "hci0"}),
        name=name, source="hci0", rssi=-55, time=advertisement_time_marker() - age,
        manufacturer_data={}, service_data={}, service_uuids=[], advertisement=None, tx_power=None,
    )
    monkeypatch.setattr(config_flow.bluetooth, "async_last_service_info", lambda *a, **kw: info)


def _configure(client, *, properties=("write-without-response",), native=True):
    client.address = ADDRESS
    client._connected_scanner = SimpleNamespace(source="hci0")
    client.services = gatt("p1")
    writer = client.services[0].characteristics[0]
    writer.properties = list(properties)
    writer.obj = ("/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/service0001/char0002", {})
    backend = client._backend = Mock(spec=BleakClientBlueZDBus if native else ESPHomeClient)
    if native:
        backend._bus = SimpleNamespace(call=AsyncMock(return_value=Message(
            message_type=MessageType.METHOD_RETURN, reply_serial=1,
        )))
    return writer


@pytest.fixture
def tempur_entry(hass, monkeypatch, mock_coordinator_connected, mock_async_ble_device_from_address):
    monkeypatch.setattr(app, "CLOCK_STARTUP_DELAY_S", 0)
    _advertise(monkeypatch)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_async_ble_device_from_address.return_value.details = {"source": "hci0"}
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Tempur China", unique_id=ADDRESS, version=5,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED_TYPE, CONFIRMED_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def runtime(hass, tempur_entry, mock_bleak_client):
    return AdjustableBedCoordinator(hass, tempur_entry), mock_bleak_client


async def test_manual_setup_requires_explicit_owner_confirmation(hass, enable_custom_integrations, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    probe = AsyncMock(return_value={"type": "progress"})
    monkeypatch.setattr(flow, "async_step_setup_progress", probe)

    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Tempur China app"})
    assert (await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS}))["step_id"] == "profile_questions"
    for answer in ({}, {CONFIRMED_ADDRESS: OTHER_ADDRESS}):
        result = await flow.async_step_profile_questions(answer)
        assert result["errors"] == {CONFIRMED_ADDRESS: "tempur_china_address_confirmation"}
    probe.assert_not_awaited()
    await finish_new_bed(flow, await flow.async_step_profile_questions({CONFIRMED_ADDRESS: ADDRESS.lower()}))
    assert TEMPUR_CHINA_RECEIVER.is_confirmed(flow._pending_entry, ADDRESS)
    probe.assert_awaited_once()


@pytest.mark.parametrize("exact_parent", [True, False])
async def test_reconfigure_probes_live_roles_without_writes(hass, enable_custom_integrations, monkeypatch,
                                                          mock_bleak_client, exact_parent):
    entry = MockConfigEntry(
        domain=const.DOMAIN, version=5, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_LINAK},
    )
    entry.add_to_hass(hass)
    _advertise(monkeypatch)
    _configure(mock_bleak_client, properties=("write",))
    if not exact_parent:
        mock_bleak_client.services[0].uuid = "unrelated"
    freshness, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)))
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id})
    result = await past_fitting_apps(hass, result)
    result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: BED_TYPE})
    assert result["step_id"] == "profile_questions"
    result = await manager.async_configure(result["flow_id"], {CONFIRMED_ADDRESS: ADDRESS})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_confirm" if exact_parent else "migration_check_failed")
    assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_LINAK
    manager.async_abort(result["flow_id"])
    assert establish.await_args.kwargs["use_services_cache"] is False
    mock_bleak_client._backend._bus.call.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()


@pytest.mark.parametrize("defect", ["stale", "name", "peer", "route", "backend", "parent", "duplicate", "read"])
async def test_runtime_failure_sends_no_frame(runtime, monkeypatch, defect):
    target, client = runtime
    writer = _configure(client)
    bus = client._backend._bus
    if defect == "stale":
        _advertise(monkeypatch, age=100)
    elif defect == "name":
        _advertise(monkeypatch, name="BASE-L")
    elif defect == "peer":
        client.address = OTHER_ADDRESS
    elif defect == "route":
        client._connected_scanner.source = "other"
    elif defect == "backend":
        client._backend = object()
    elif defect == "parent":
        client.services[0].uuid = "unrelated"
    elif defect == "duplicate":
        client.services[0].characteristics.append(writer)
    else:
        writer.properties = ["read"]
    assert not await target.async_connect()
    bus.call.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


def test_proxy_requires_write_without_response(mock_bleak_client):
    writer = _configure(mock_bleak_client, properties=("write",), native=False)
    with pytest.raises(BedNotConnectedError) as raised:
        TEMPUR_CHINA_RECEIVER.resolve_roles(mock_bleak_client, ADDRESS)
    assert raised.value.translation_key == "tempur_china_proxy_write"
    writer.properties = ["write-without-response"]
    assert TEMPUR_CHINA_RECEIVER.resolve_roles(mock_bleak_client, ADDRESS).writer is writer


@pytest.mark.parametrize("fresh_table", [False, True])
async def test_proxy_must_refresh_the_gatt_table(runtime, mock_establish_connection, monkeypatch, fresh_table):
    target, initial = runtime
    _configure(initial, native=False)
    refreshed = Mock(is_connected=True, write_gatt_char=AsyncMock(), disconnect=AsyncMock())
    writer = _configure(refreshed, native=False)

    async def disconnect():
        initial.is_connected = False

    initial.disconnect.side_effect = disconnect
    mock_establish_connection.side_effect = [initial, refreshed] if fresh_table else lambda *a, **kw: initial
    clear = AsyncMock(return_value=fresh_table)
    monkeypatch.setattr(coordinator_connection, "async_clear_proxy_gatt_cache", clear)
    assert await target.async_connect() is fresh_table
    assert clear.await_args.kwargs["require_device_clear"] is True
    initial.write_gatt_char.assert_not_awaited()
    if fresh_table:
        assert refreshed.write_gatt_char.await_count == 1
        assert refreshed.write_gatt_char.await_args.args[1].startswith(bytes.fromhex("e7 80 01"))
        refreshed.write_gatt_char.reset_mock()
        assert mock_establish_connection.await_count == 2
        assert all(call.kwargs["use_services_cache"] is False for call in mock_establish_connection.await_args_list)
        await target.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
        refreshed.write_gatt_char.assert_awaited_once_with(writer, BUTTONS["preset_flat"], response=False)
    else:
        refreshed.write_gatt_char.assert_not_awaited()


async def test_hold_skips_busy_refresh_before_neutral(runtime):
    target, client = runtime
    _configure(client)
    assert await target.async_connect()
    bus = client._backend._bus
    events = []
    with virtual_clock() as clock:
        start = clock.time()

        async def write(message):
            events.append((round(1000 * (clock.time() - start)), message.body[0]))
            if len(events) == 1:
                await asyncio.sleep(0.150)
            return bus.call.return_value

        bus.call.side_effect = write
        await target.async_execute_controller_command(lambda ctrl: ctrl.hold_control("back_up", 250))
    assert events == [(0, MOVES["back_up"]), (200, MOVES["back_up"]), (250, RELEASE)]


@pytest.mark.parametrize(("busy_ticks", "neutral_times"), [
    ((0,), (250, 260)),
    ((0, 100, 200), ()),
    ((100, 200), (275, 285)),
])
async def test_bluez_busy_directions_skip_to_the_next_hold_tick(runtime, hass, busy_ticks, neutral_times):
    target, client = runtime
    _configure(client)
    assert await target.async_connect()
    bus = client._backend._bus
    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)
    busy_reply = Message(message_type=MessageType.ERROR, reply_serial=1, error_name=BLUEZ_ERROR_IN_PROGRESS)
    events = []
    with virtual_clock() as clock:
        start = clock.time()

        async def write(message):
            frame = message.body[0]
            tick = round(1000 * (clock.time() - start))
            events.append((tick, frame))
            if frame == RELEASE:
                if events[-2][1] != RELEASE:
                    # The neutral still retries a definite pre-transmit rejection.
                    return busy_reply
            elif tick in busy_ticks:
                await asyncio.sleep(0.075 if tick == 200 else 0.05)
                return busy_reply
            return bus.call.return_value

        bus.call.side_effect = write
        await hass.services.async_call(
            const.DOMAIN, "hold_control", {"device_id": device_id, "control": "back_up", "duration": 0.25}, blocking=True,
        )
    assert events[:3] == [(0, MOVES["back_up"]), (100, MOVES["back_up"]), (200, MOVES["back_up"])]
    assert events[3:] == [(tick, RELEASE) for tick in neutral_times]


@pytest.mark.parametrize("ending", ["stop", "release", "expiry"])
async def test_cancelled_hold_releases_as_soon_as_pending_busy_reply_settles(
    hass, enable_custom_integrations, tempur_entry, mock_bleak_client, ending,
):
    writer = _configure(mock_bleak_client)
    bus = mock_bleak_client._backend._bus
    assert await hass.config_entries.async_setup(tempur_entry.entry_id)
    await hass.async_block_till_done()
    target = entry_runtime(hass, tempur_entry.entry_id)
    device = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, ADDRESS), tempur_entry.entry_id)
    assert device is not None
    lease = {"hold_owner": "card", "hold_generation": 1} if ending != "stop" else {}
    events = []
    cancelled_at = []
    pending = asyncio.Event()

    try:
        with virtual_clock() as clock:
            start = clock.time()

            def elapsed_ms() -> int:
                return round(1000 * (clock.time() - start))

            async def write(message):
                assert message.path == writer.obj[0]
                tick = elapsed_ms()
                events.append((tick, message.body[0]))
                if tick == 100:
                    pending.set()
                    await target.cancel_command.wait()
                    cancelled_at.append(elapsed_ms())
                    await asyncio.sleep(0.03)
                    return Message(
                        message_type=MessageType.ERROR, reply_serial=1,
                        error_name=BLUEZ_ERROR_IN_PROGRESS,
                    )
                return bus.call.return_value

            bus.call.side_effect = write
            hold = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "hold_control", {
                    "device_id": device.id, "control": "back_up",
                    "duration": 0.12 if ending == "expiry" else 0.25, **lease,
                }, blocking=True,
            ))
            await asyncio.wait_for(pending.wait(), 0.2)
            if ending != "expiry":
                await asyncio.sleep(0.02)
                await hass.services.async_call(
                    const.DOMAIN, "stop_all", {"device_id": device.id, **lease}, blocking=True,
                )
            await hold
            assert elapsed_ms() == 150

        assert cancelled_at == [120]
        assert events == [(0, MOVES["back_up"]), (100, MOVES["back_up"]), (150, RELEASE)]
    finally:
        assert await hass.config_entries.async_unload(tempur_entry.entry_id)


@pytest.mark.parametrize("timeout", [False, True])
async def test_hold_surfaces_late_write_failure_after_neutral(runtime, hass, timeout):
    target, client = runtime
    writer = _configure(client)
    assert await target.async_connect()
    bus = client._backend._bus
    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)
    events = []
    with virtual_clock() as clock:
        start = clock.time()

        async def write(message):
            assert message.path == writer.obj[0]
            frame = message.body[0]
            events.append((round(1000 * (clock.time() - start)), frame))
            if frame == MOVES["back_up"]:
                await asyncio.sleep(0.30)
                if timeout:
                    raise TimeoutError("late backend timeout")
                return Message(
                    message_type=MessageType.ERROR, reply_serial=1, error_name="org.bluez.Error.Failed",
                )
            return bus.call.return_value

        bus.call.side_effect = write
        with pytest.raises(BedCommandTimedOutError if timeout else BedCommandFailedError) as raised:
            await hass.services.async_call(
                const.DOMAIN, "hold_control", {"device_id": device_id, "control": "back_up", "duration": 0.25}, blocking=True,
            )
    assert events == [(0, MOVES["back_up"]), (300, RELEASE)]
    cause = raised.value.__cause__
    if timeout:
        assert isinstance(cause, TimeoutError) and str(cause) == "late backend timeout"
    else:
        assert isinstance(cause, BleakDBusError) and cause.dbus_error == "org.bluez.Error.Failed"


@pytest.mark.parametrize("response", [False, True])
async def test_public_controls_emit_only_frozen_frames(runtime, hass, monkeypatch, response):
    target, client = runtime
    writer = _configure(client, properties=("write" if response else "write-without-response",))
    bus = client._backend._bus
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, TempurChinaController)
    assert not controller.supports_memory_programming
    assert not _position_number_specs(target)
    assert not controller.supports_lights and not controller.supports_massage
    assert controller.alarm_capability.slots == 3
    assert bus.call.await_args.args[0].body[0].startswith(bytes.fromhex("e7 80 01"))
    bus.call.reset_mock()

    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)
    for spec in controller.controller_button_specs:
        if spec.key not in BUTTONS:
            continue
        entity = ControllerActionButton(target, spec)
        entity.hass = hass
        await entity.async_press()
    assert [call.args[0].body[0] for call in bus.call.await_args_list] == list(BUTTONS.values())

    await hass.services.async_call(const.DOMAIN, "goto_preset", {"device_id": device_id, "preset": 1}, blocking=True)
    assert bus.call.await_args.args[0].body[0] == MEMORY
    for now, frame in CLOCKS:
        monkeypatch.setattr(qualified.dt_util, "now", lambda now=now: now)
        await hass.services.async_call(const.DOMAIN, "sync_clock", {"device_id": device_id}, blocking=True)
        assert bus.call.await_args.args[0].body[0] == frame
    for control, frame in MOVES.items():
        bus.call.reset_mock()
        with virtual_clock() as clock:
            events = []
            start = clock.time()

            async def write(message, events=events, start=start):
                events.append((round(1000 * (clock.time() - start)), message.body[0]))
                return bus.call.return_value

            bus.call.side_effect = write
            await hass.services.async_call(
                const.DOMAIN, "hold_control", {"device_id": device_id, "control": control, "duration": 0.25}, blocking=True,
            )
        assert events == [(0, frame), (100, frame), (200, frame), (250, RELEASE)]
        for call in bus.call.await_args_list:
            message = call.args[0]
            assert message.path == writer.obj[0]
            assert message.body[1]["type"].value == ("request" if response else "command")

    bus.call.reset_mock()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(const.DOMAIN, "goto_preset", {"device_id": device_id, "preset": 2}, blocking=True)
    bus.call.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()


async def test_dual_properties_use_write_command_for_startup_clock(runtime, monkeypatch):
    monkeypatch.setattr(app, "CLOCK_STARTUP_DELAY_S", STARTUP_CLOCK_DELAY_S)
    target, client = runtime
    _configure(client, properties=("write", "write-without-response"))
    now, expected = CLOCKS[0]
    monkeypatch.setattr(qualified.dt_util, "now", lambda: now)
    bus = client._backend._bus
    writes = []

    async def record(message):
        writes.append((asyncio.get_running_loop().time(), message.body[0], message.body[1]["type"].value))
        return bus.call.return_value

    bus.call.side_effect = record
    with virtual_clock() as clock:
        start = clock.time()
        assert await target.async_connect()
    assert [(payload, mode) for _, payload, mode in writes] == [(expected, "command")]
    assert writes[0][0] - start == pytest.approx(0.3)
    target._cancel_disconnect_timer()


@pytest.mark.parametrize("cancel_repeat", [False, True])
async def test_snore_restoration_repeats_flat_after_120_seconds(runtime, cancel_repeat):
    target, client = runtime
    _configure(client)
    with virtual_clock() as clock:
        assert await target.async_connect()
        controller = target.controller
        assert isinstance(controller, TempurChinaController)
        restore = next(spec for spec in controller.controller_button_specs
                       if spec.key == "tempur_china_restore_flat")
        start = clock.time()
        writes = []
        bus = client._backend._bus

        async def record(message):
            writes.append((round(clock.time() - start), message.body[0]))
            return bus.call.return_value

        bus.call.side_effect = record

        async def stop():
            await asyncio.sleep(1)
            await target.async_stop_command()

        if cancel_repeat:
            await asyncio.gather(target.async_execute_controller_command(restore.press_fn), stop())
        else:
            await target.async_execute_controller_command(restore.press_fn)
    flat = BUTTONS["preset_flat"]
    if cancel_repeat:
        # The pressed Stop ends the running Flat with a motor key.
        assert writes == [(0, flat), (1, MOVES["back_up"]), (1, MOVES["back_up"]), (1, RELEASE)]
    else:
        assert writes == [(0, flat), (120, flat)]
    target._cancel_disconnect_timer()


@pytest.mark.parametrize("end", ["stop", "caller", "new_link"])
async def test_release_settles_only_the_original_submitted_write(runtime, end):
    target, client = runtime
    writer = _configure(client, native=False)
    # Setup normally clears the proxy GATT cache and reconnects before admitting it.
    target._async_refresh_proxy_gatt_client = AsyncMock()
    assert await target.async_connect()
    client.write_gatt_char.reset_mock()
    submitted, finish = asyncio.Event(), asyncio.Event()
    replacement = Mock(is_connected=True, write_gatt_char=AsyncMock())

    async def write(_char, frame, *, response):
        if frame == MOVES["back_up"]:
            submitted.set()
            await finish.wait()

    client.write_gatt_char.side_effect = write
    async with asyncio.timeout(2):
        motion = asyncio.create_task(target.async_execute_controller_command(lambda ctrl: ctrl.hold_control("back_up", 500)))
        await submitted.wait()
        if end == "caller":
            motion.cancel()
            stopped = motion
        else:
            stopped = target.admit_stop_command()
        if end == "new_link":
            target._client = replacement
        await asyncio.sleep(0)
        assert not stopped.done()
        assert written(client) == [MOVES["back_up"]]
        finish.set()
        if end == "new_link":
            with pytest.raises(BedNotConnectedError):
                await stopped
            await asyncio.gather(motion, return_exceptions=True)
        elif end == "caller":
            with pytest.raises(asyncio.CancelledError):
                await motion
        else:
            await stopped
            await motion
    assert written(client) == [MOVES["back_up"], *([] if end == "new_link" else [RELEASE])]
    assert all(call.args[0] is writer and call.kwargs == {"response": False} for call in client.write_gatt_char.await_args_list)
    replacement.write_gatt_char.assert_not_awaited()


async def test_set_alarm_writes_the_whole_three_slot_table(runtime, hass):
    target, client = runtime
    _configure(client)
    bus = client._backend._bus
    assert await target.async_connect()
    assert isinstance(target.controller, TempurChinaController)
    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)

    async def set_alarm(**data) -> bytes:
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": device_id, **data}, blocking=True,
        )
        return bus.call.await_args.args[0].body[0]

    # The app's four sealed alarm tables, reached slot by slot.
    assert await set_alarm(
        enabled=True, time="07:30", weekdays=["monday", "wednesday", "friday"],
        wake_action="zero_g", massage=True,
    ) == bytes.fromhex("ed 80 03 07 1e aa 12 00 00 00 00 00 00 00 00 ae")
    assert await set_alarm(
        enabled=True, time="08:05", weekdays=["saturday"], wake_action="tv", massage=True,
    ) == bytes.fromhex("ed 80 03 08 05 81 32 00 00 00 00 00 00 00 00 cf")
    assert await set_alarm(enabled=True, time="06:00", wake_action="zero_g") == codec.alarm_table(
        3, bytes.fromhex("06 00 7f 10")
    )
    assert await set_alarm(
        enabled=True, slot=3, time="23:59", weekdays=["saturday", "sunday"], wake_action="tv",
    ) == bytes.fromhex("ed 80 03 06 00 7f 10 00 00 00 00 17 3b c1 30 b7")
    await set_alarm(enabled=False, slot=1)
    assert await set_alarm(enabled=False, slot=3) == bytes.fromhex(
        "ed 80 03 00 00 00 00 00 00 00 00 00 00 00 00 8f"
    )


async def test_alarm_table_keeps_only_alarms_the_bed_received(runtime, hass, freezer):
    target, client = runtime
    writer = _configure(client)
    bus = client._backend._bus
    assert await target.async_connect()
    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)
    freezer.move_to(datetime(2026, 12, 6, 12, 0, tzinfo=dt_util.get_default_time_zone()))

    async def set_alarm(**data) -> bytes:
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": device_id, "wake_action": "zero_g", **data}, blocking=True,
        )
        return bus.call.await_args.args[0].body[0]

    async def fail(message):
        assert message.path == writer.obj[0]
        return Message(message_type=MessageType.ERROR, reply_serial=1, error_name="org.bluez.Error.Failed")

    bus.call.side_effect = fail
    with pytest.raises(BedCommandFailedError):
        await set_alarm(enabled=True, slot=3, time="23:59", weekdays=["sunday"])
    stops = []

    async def busy_then_stop(message):
        # Stop arrives while BlueZ refuses the write, so it is never retried.
        bus.call.side_effect = None
        stops.append(asyncio.ensure_future(target.async_stop_command()))
        await asyncio.sleep(0)
        return Message(message_type=MessageType.ERROR, reply_serial=1, error_name=BLUEZ_ERROR_IN_PROGRESS)

    bus.call.side_effect = busy_then_stop
    await set_alarm(enabled=True, slot=3, time="22:00", weekdays=["sunday"])
    await asyncio.gather(*stops)
    # Once, at 06:00 tomorrow: sent until it has gone off.
    assert await set_alarm(enabled=True, time="06:00") == codec.alarm_table(3, bytes.fromhex("06 00 7f 10"))
    assert await set_alarm(enabled=True, slot=2, time="07:30", weekdays=["monday"]) == codec.alarm_table(
        3, bytes.fromhex("06 00 7f 10 07 1e a0 10")
    )
    freezer.move_to(datetime(2026, 12, 7, 6, 0, tzinfo=dt_util.get_default_time_zone()))
    assert await set_alarm(enabled=False, slot=3) == codec.alarm_table(3, bytes.fromhex("00 00 00 00 07 1e a0 10"))
    # After the clocks go back, the second 01:15 comes after the first 01:30.
    assert str(dt_util.get_default_time_zone()) == "US/Pacific"
    freezer.move_to(datetime(2026, 10, 31, 12, 0, tzinfo=dt_util.UTC))
    assert await set_alarm(enabled=True, time="01:30") == codec.alarm_table(
        3, bytes.fromhex("01 1e 7f 10 07 1e a0 10")
    )
    freezer.move_to(datetime(2026, 11, 1, 9, 15, tzinfo=dt_util.UTC))
    assert await set_alarm(enabled=False, slot=3) == codec.alarm_table(3, bytes.fromhex("00 00 00 00 07 1e a0 10"))
    # A one-time 06:00 request that only reaches the bed at 06:01 would go off a
    # day late, so it is refused and the table is unchanged.
    zone = dt_util.get_default_time_zone()
    freezer.move_to(datetime(2026, 12, 8, 6, 1, tzinfo=zone))
    saved = target.controller.persisted_app_state
    bus.call.reset_mock()
    with raises_key("alarm_time_passed"):
        await target.async_execute_controller_command(lambda controller: controller.configure_alarm(AlarmRequest(
            enabled=True, hour=6, minute=0, wake_action="zero_g",
            reference_time=datetime(2026, 12, 8, 5, 59, tzinfo=zone),
        )))
    bus.call.assert_not_awaited()
    assert target.controller.persisted_app_state == saved


async def test_alarm_table_survives_a_restart_through_app_state(runtime):
    target, _ = runtime
    saved = {"alarms": [
        None, [6, 0, [], "zero_g", False, "2026-12-07T06:00:00+01:00"], [23, 59, [5, 6], "tv", False, None],
    ]}
    controller = TempurChinaController(target)
    controller.restore_persisted_app_state(saved)
    assert controller.persisted_app_state == saved
    assert app.alarm_table([slot and slot[0] for slot in controller._alarms]) == codec.alarm_table(
        3, bytes.fromhex("00 00 00 00 06 00 7f 10 17 3b c1 30")
    )
    controller.restore_persisted_app_state({"alarms": [
        [25, 0, [], "zero_g", False, "2026-12-07T06:00:00+01:00"], [6, 0, [], "tv", False, None], "x",
    ]})
    assert controller.persisted_app_state == {"alarms": [None, None, None]}
