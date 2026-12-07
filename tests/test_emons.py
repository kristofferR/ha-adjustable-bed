"""Emons setup admission and original-link movement cleanup."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.exc import BleakError
from bluetooth_data_tools import parse_advertisement_data
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.emons import (
    EmonsController,
    require_advertisement,
    resolve_writer,
)
from custom_components.adjustable_bed.bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    advertisement_time_marker,
)
from custom_components.adjustable_bed.codec.emons import SERVICE_UUID, WRITE_UUID
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import (
    _async_preview_labels,
    reconfigure_context,
)
from tests.form_helpers import select_options, suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_EMONS
CONFIRM = const.CONF_EMONS_CONFIRMED_ADDRESS
OTHER = "11:22:33:44:55:77"
START = bytes.fromhex("1d 5c 55 00 00 00 db 56")
RELEASE = bytes.fromhex("1d 5c 55 00 00 00 0e 23")
CANCEL = bytes.fromhex("1d 5c 55 00 00 00 83 ae")
SCANS = json.loads((Path(__file__).parent / "fixtures" / "emons_vectors.json").read_text())["scan_inputs"]
RAW_PACKETS = {scan["id"]: bytes.fromhex(scan["bytes"]) for scan in SCANS}


def receiver(*, properties=("write-without-response",), address=ADDRESS):
    writer = SimpleNamespace(
        uuid=WRITE_UUID, handle=2, properties=properties,
        obj=("/org/bluez/hci0/dev_fixture/service001/char002",), descriptors=[],
    )
    client = SimpleNamespace(
        address=address, is_connected=True,
        services=[SimpleNamespace(uuid=SERVICE_UUID, characteristics=[writer])],
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(), start_notify=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client, writer


@pytest.fixture
def observation(monkeypatch, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.address = info.device.address = ADDRESS
    info.service_uuids = [SERVICE_UUID]
    info.raw = RAW_PACKETS["service-complete"]
    info.time = advertisement_time_marker()
    info.rssi = -55
    monkeypatch.setattr("homeassistant.components.bluetooth.async_last_service_info", lambda *_a, **_k: info)
    return info


@pytest.mark.parametrize("scan", SCANS, ids=[scan["id"] for scan in SCANS])
def test_exact_service_only_suggests_an_app(observation, scan):
    packet = parse_advertisement_data((bytes.fromhex(scan["bytes"]),))
    observation.name = observation.device.name = packet.local_name or "Receiver"
    observation.service_uuids = list(packet.service_uuids)
    result = detect_bed_type_detailed(observation)
    assert (result.bed_type == BED) is scan["matches"]
    assert result.confidence < 0.7


@pytest.mark.parametrize("packet", ["service-complete", "service-incomplete", "local-name-alone", None])
def test_receiver_requires_service_in_the_current_raw_packet(hass, observation, packet):
    observation.raw = RAW_PACKETS[packet] if packet is not None else None
    assert observation.service_uuids == [SERVICE_UUID]
    if packet in {"service-complete", "service-incomplete"}:
        require_advertisement(hass, ADDRESS)
    else:
        with pytest.raises(BedNotConnectedError) as error:
            require_advertisement(hass, ADDRESS)
        assert error.value.translation_key == "emons_advertisement"


def test_new_name_only_packet_cannot_refresh_old_service_evidence(hass, observation, monkeypatch):
    previous = SimpleNamespace(
        address=ADDRESS, device=observation.device, rssi=-55,
        raw=RAW_PACKETS["service-complete"],
        time=observation.time - MAX_ADVERTISEMENT_AGE_SECONDS - 1,
    )
    observation.raw = RAW_PACKETS["local-name-alone"]
    monkeypatch.setattr(
        "homeassistant.components.bluetooth.async_last_service_info",
        lambda *_args, connectable: observation if connectable else previous,
    )
    with pytest.raises(BedNotConnectedError) as error:
        require_advertisement(hass, ADDRESS)
    assert error.value.translation_key == "emons_advertisement"


@pytest.mark.parametrize("route,status", [
    ("manual", "ok"),
    ("discovery", "ok"),
    ("manual", "advertisement"),
    ("manual", "writer"),
    ("manual", "management"),
    ("reconfigure", "ok"),
    ("reconfigure", "writer"),
])
async def test_normal_flow_checks_owner_then_live_receiver(
    hass, enable_custom_integrations, monkeypatch, observation, route, status,
):
    manager = hass.config_entries.flow
    client, _ = receiver(properties=("write",) if status == "writer" else ("write-without-response",))
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    device.name = "Receiver"
    if status == "advertisement":
        observation.raw = RAW_PACKETS["local-name-alone"]
    if status == "management":
        management = pytest.importorskip("habluetooth.client_mgmt").HaMgmtClient
        client._backend = Mock(spec=management)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)

    entry = None
    before = {}
    if route == "reconfigure":
        entry = MockConfigEntry(
            domain=const.DOMAIN, title="Existing bed", unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Existing bed", "bed_type": BED,
                  "protocol_variant": "m1", CONFIRM: ADDRESS},
        )
        entry.add_to_hass(hass)
        before = dict(entry.data)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(result["flow_id"], {"bed_type": BED})
    elif route == "discovery":
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=observation)
        assert result["step_id"] == "bluetooth_disambiguate", result
        result = await manager.async_configure(result["flow_id"], {"bed_type_choice": BED})
        assert result["step_id"] == "bluetooth_confirm", result
        assert BED in select_options(result, "bed_type")
        result = await manager.async_configure(result["flow_id"], {"bed_type": BED})
    else:
        result = await _typed(hass, BED)

    assert result["step_id"] == "profile_questions"
    assert suggested(result, CONFIRM) is None
    flow_id = result["flow_id"]
    rejected = await manager.async_configure(flow_id, {CONFIRM: OTHER, "protocol_variant": "m2"})
    assert rejected["errors"] == {CONFIRM: "emons_address_confirmation"}
    connect.assert_not_awaited()
    result = await manager.async_configure(flow_id, {CONFIRM: ADDRESS.lower(), "protocol_variant": "m2"})
    if entry is None:
        result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    if entry is not None:
        assert result["step_id"] == ("migration_confirm" if status == "ok" else "migration_check_failed")
        assert dict(entry.data) == before
        if status == "ok":
            result = await manager.async_configure(flow_id, {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data["protocol_variant"] == "m2"
        else:
            manager.async_abort(flow_id)
    else:
        assert result["step_id"] == "verify_connection"
        if status == "ok":
            # Entry setup is independent of the flow's write-free verification.
            monkeypatch.setattr("custom_components.adjustable_bed.async_setup_entry", AsyncMock(return_value=True))
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"]["protocol_variant"] == "m2"
            assert result["data"][CONFIRM].upper() == ADDRESS
        else:
            if status == "management":
                assert "Select a compatible ESPHome Bluetooth proxy" in result["description_placeholders"]["capabilities"]
            elif status == "advertisement":
                assert "recent raw Bluetooth advertisement" in result["description_placeholders"]["capabilities"]
            with pytest.raises(InvalidData):
                await manager.async_configure(flow_id, {"action": "finish"})
            manager.async_abort(flow_id)
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()
    client.read_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("fault", ["address", "duplicate_writer", "wrong_service"])
def test_writer_identity_requires_exact_service_and_address(fault):
    client, writer = receiver(address=OTHER if fault == "address" else ADDRESS)
    if fault == "duplicate_writer":
        client.services[0].characteristics.append(writer)
    elif fault == "wrong_service":
        client.services[0].uuid = "0000ffe5-0000-1000-8000-00805f9b34fb"
    with pytest.raises(BedNotConnectedError):
        resolve_writer(client, ADDRESS)


@pytest.mark.parametrize("proxy", ["uncached", "refreshed", "wrong_writer", "rerouted", "no_clear"])
@pytest.mark.parametrize("live_setup", [False, True])
async def test_proxy_checks_a_refreshed_gatt_table(
    hass, enable_custom_integrations, monkeypatch, observation, proxy, live_setup,
    mock_establish_connection, mock_async_ble_device_from_address,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    cached, _ = receiver()
    fresh, _ = receiver(properties=("write",) if proxy == "wrong_writer" else ("write-without-response",))
    flags = 0 if proxy == "uncached" else BluetoothProxyFeature.REMOTE_CACHING
    if proxy not in {"uncached", "no_clear"}:
        flags |= BluetoothProxyFeature.CACHE_CLEARING
    for client in (cached, fresh):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = int(flags)
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
    if proxy == "rerouted":
        fresh._connected_scanner.source = "other-proxy"
    clients = [cached] if proxy in {"uncached", "no_clear"} else [cached, fresh]
    verified = proxy in {"uncached", "refreshed"}
    evidence, device = _fresh_gate("proxy", -55)
    device.address = ADDRESS
    if live_setup:
        connect = mock_establish_connection
        connect.side_effect = clients
        mock_async_ble_device_from_address.return_value.address = ADDRESS
        entry = MockConfigEntry(
            domain=const.DOMAIN, data={"address": ADDRESS, "bed_type": BED,
                                       CONFIRM: ADDRESS, "protocol_variant": "m0"},
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is verified
        finally:
            await coordinator.async_shutdown()
    else:
        connect = AsyncMock(side_effect=clients)
        monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_k: (evidence, device))
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        report = await flow._probe_capabilities(
            ADDRESS, None, BED, "m0", emons_selection={CONFIRM: ADDRESS},
        )
        assert report.emons_receiver_valid is verified
    assert connect.await_count == len(clients)
    assert all(call.kwargs["use_services_cache"] is False for call in connect.await_args_list)
    assert cached.clear_cache.await_count == len(clients) - 1
    for client in clients:
        client.disconnect.assert_awaited_once()
        client.read_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()


@pytest.fixture
def runtime(hass, observation):
    entry = MockConfigEntry(
        domain=const.DOMAIN, data={"address": ADDRESS, "bed_type": BED,
                                   CONFIRM: ADDRESS, "protocol_variant": "m0"},
    )
    entry.add_to_hass(hass)
    return AdjustableBedCoordinator(hass, entry)


async def bind(coordinator, client, model="m0"):
    controller = EmonsController(coordinator, model)
    coordinator._client = client
    coordinator._controller = controller
    await controller.async_on_connect(SimpleNamespace(
        client=client, address=ADDRESS, is_current=lambda: True,
    ))
    return controller


async def test_migration_preview_lists_static_controls_under_the_real_address(
    hass, runtime, enable_custom_integrations, mock_establish_connection,
):
    data = {**runtime.entry.data, "protocol_variant": "m2"}
    labels = await _async_preview_labels(hass, runtime.entry, data)
    assert labels is not None
    assert labels[f"{ADDRESS}_both"] == ("cover", "Back and legs")
    assert f"{ADDRESS}_head" not in labels
    mock_establish_connection.assert_not_awaited()


async def test_runtime_connection_still_requires_owner_address(hass, runtime):
    hass.config_entries.async_update_entry(
        runtime.entry, data={**runtime.entry.data, CONFIRM: OTHER},
    )
    client, _ = receiver()
    with pytest.raises(BedNotConnectedError) as error:
        await bind(runtime, client)
    assert error.value.translation_key == "emons_receiver"
    client.write_gatt_char.assert_not_awaited()


async def test_runtime_command_reports_unsupported_management_backend(
    runtime, mock_establish_connection, mock_async_ble_device_from_address,
):
    management = pytest.importorskip("habluetooth.client_mgmt").HaMgmtClient
    client, _ = receiver()
    client._backend = Mock(spec=management)
    mock_establish_connection.return_value = client
    mock_establish_connection.side_effect = None
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    runtime._max_retries = 1
    try:
        with pytest.raises(BedNotConnectedError) as error:
            await runtime.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
        assert error.value.translation_key == "emons_management_backend"
        assert not runtime.is_connected
    finally:
        await runtime.async_shutdown()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("model", "third"), [("m0", "head"), ("m1", "head"), ("m2", "both")])
async def test_movement_axes_and_confirmed_preset_saves(runtime, model, third):
    client, writer = receiver()
    controller = await bind(runtime, client, model)
    assert tuple(spec.key for spec in controller.motor_control_specs) == ("back", "legs", third)
    assert controller.memory_slot_count == 2
    assert not controller.supports_stop_all
    cancel, *others = controller.controller_button_specs
    saves = [spec for spec in others if spec.key.startswith(("emons_save", "program_memory"))]
    assert len(saves) == 4
    assert all(spec.enforce_confirmation and spec.requires_confirmation and spec.hold is None for spec in saves)
    client.write_gatt_char.assert_not_awaited()
    with virtual_clock():
        await controller.hold_control(f"{third}_up", 50)
    await cancel.press_fn(controller)
    assert [call.args for call in client.write_gatt_char.await_args_list] == [
        (writer, bytes.fromhex("1d 5c 55 00 00 00 20 11")), (writer, RELEASE), (writer, CANCEL),
    ]
    assert all(call.kwargs == {"response": False} for call in client.write_gatt_char.await_args_list)


@pytest.mark.parametrize("end", ["stop", "cancel", "failure", "replaced", "backend_replaced"])
async def test_submitted_motion_settles_before_one_original_link_release(runtime, end):
    client, writer = receiver()
    controller = await bind(runtime, client)
    entered, reply = asyncio.Event(), asyncio.Event()
    replacement, _ = receiver()

    async def write(_writer, data, *, response):
        assert not response
        if data == START:
            entered.set()
            await reply.wait()
            if end == "failure":
                raise BleakError("write failed")

    client.write_gatt_char.side_effect = write
    move = asyncio.create_task(controller.hold_control("back_up", 250))
    await entered.wait()
    if end == "stop":
        runtime.cancel_command.set()
    elif end == "cancel":
        move.cancel()
        await asyncio.sleep(0)
    elif end == "replaced":
        await bind(runtime, replacement)
    elif end == "backend_replaced":
        client._backend = object()
    assert client.write_gatt_char.await_count == 1
    reply.set()
    if end == "failure":
        with pytest.raises(BleakError, match="write failed"):
            await move
    elif end == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await move
    elif end in {"replaced", "backend_replaced"}:
        with pytest.raises(BedNotConnectedError):
            await move
    else:
        await move
    expected = [(writer, START)]
    if end not in {"replaced", "backend_replaced"}:
        expected.append((writer, RELEASE))
    assert [call.args for call in client.write_gatt_char.await_args_list] == expected
    replacement.write_gatt_char.assert_not_awaited()


async def test_expired_motion_waiting_for_the_writer_leaves_link_untouched(runtime):
    client, _ = receiver()
    controller = await bind(runtime, client)
    with virtual_clock():
        async with controller._ble_lock:
            await controller.hold_control("back_up", 10)
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("end", ["stop", "deadline", "cancel"])
async def test_bluez_in_progress_retry_cannot_start_overtaken_motion(runtime, end):
    client, _ = receiver()
    backend_type = pytest.importorskip("bleak.backends.bluezdbus.client").BleakClientBlueZDBus
    backend = Mock(spec=backend_type)
    client._backend = backend
    entered, reply = asyncio.Event(), asyncio.Event()

    async def call(message):
        if message.body[0] == START:
            entered.set()
            await reply.wait()
            return SimpleNamespace(error_name="org.bluez.Error.InProgress")
        pytest.fail("A rejected BlueZ write does not need release")

    backend._bus = SimpleNamespace(call=AsyncMock(side_effect=call))
    controller = await bind(runtime, client)
    with virtual_clock() as clock:
        move = asyncio.create_task(controller.hold_control("back_up", 250))
        await entered.wait()
        if end == "stop":
            runtime.cancel_command.set()
        elif end == "cancel":
            move.cancel()
            await asyncio.sleep(0)
        else:
            await asyncio.sleep(0.3)
            assert clock.time() >= 0.25
        reply.set()
        if end == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await move
        else:
            await move
    assert [item.args[0].body[0] for item in backend._bus.call.await_args_list] == [START]
    client.write_gatt_char.assert_not_awaited()


async def test_scheduler_stop_settles_movement_without_sending_a_second_release(runtime, monkeypatch):
    client, writer = receiver()
    await bind(runtime, client)
    monkeypatch.setattr(runtime, "async_ensure_connected", AsyncMock(return_value=True))
    entered, reply = asyncio.Event(), asyncio.Event()

    async def write(_writer, data, *, response):
        assert not response
        if data == START:
            entered.set()
            await reply.wait()

    client.write_gatt_char.side_effect = write
    movement = asyncio.create_task(runtime.async_execute_controller_command(
        lambda ctrl: ctrl.hold_control("back_up", 500),
    ))
    await entered.wait()
    stop = runtime.admit_stop_command()
    assert not stop.done()
    reply.set()
    await asyncio.gather(movement, stop)
    assert [call.args for call in client.write_gatt_char.await_args_list] == [
        (writer, START), (writer, RELEASE),
    ]


async def test_write_timeout_propagates_after_the_dwell_deadline(runtime):
    client, writer = receiver()
    controller = await bind(runtime, client)

    async def write(_writer, data, *, response):
        assert not response
        if data == START:
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(TimeoutError):
        await controller.hold_control("back_up", 250)
    assert [call.args for call in client.write_gatt_char.await_args_list] == [
        (writer, START), (writer, RELEASE),
    ]


def frames(*codes):
    from custom_components.adjustable_bed.codec.emons import command

    return [command(code) for code in codes]


def sent(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


async def test_model_0_vibration_resends_the_current_wave_and_intensity(runtime):
    client, _ = receiver()
    controller = await bind(runtime, client)
    switch, = controller.controller_switch_specs
    waves = {spec.key: spec for spec in controller.controller_button_specs if "wave" in spec.key}
    assert controller.auto_enable_massage and controller.massage_timer_options == [10, 20, 30]
    await switch.set_fn(controller, True)
    await controller.set_massage_intensity("all", 2)
    await waves["emons_massage_wave_3"].press_fn(controller)
    await controller.set_massage_timer(20)
    await switch.set_fn(controller, False)
    # The app's own frames: start on the 10 minute timer at wave 1, intensity 1.
    assert sent(client) == [
        *frames(0x91, 0x1A, 0x37, 0x1A),
        *frames(0x65),
        *frames(0x7C, 0x65),
        *frames(0xCB, 0x30, 0x1A, 0x7C, 0x65),
        *frames(0xCB),
    ]


async def test_model_0_stops_a_sounding_alarm(runtime):
    from custom_components.adjustable_bed.state_keys import MASSAGE_ACTIVE

    client, _ = receiver()
    controller = await bind(runtime, client)
    switch, = controller.controller_switch_specs
    await switch.set_fn(controller, True)
    client.write_gatt_char.reset_mock()
    stop = next(s for s in controller.controller_button_specs if s.key == "emons_stop_alarm")
    assert stop.entity_registry_enabled_default
    await stop.press_fn(controller)
    assert runtime.controller_state[MASSAGE_ACTIVE] is False
    assert sent(client) == [bytes.fromhex("1d 5c 55 00 00 00 83 ae"), bytes.fromhex("1d 5c 55 00 00 00 cb 66")]


@pytest.mark.parametrize("model", ["m1", "m2"])
async def test_models_without_vibration_keep_only_the_sleep_timer_and_clock(runtime, model):
    client, _ = receiver()
    controller = await bind(runtime, client, model)
    assert not controller.supports_massage and not controller.supports_massage_timer
    assert controller.controller_switch_specs == () and controller.alarm_capability is None
    assert not any(s.key in ("emons_stop_alarm", "emons_massage_wave_1") for s in controller.controller_button_specs)
    assert controller.supports_clock_sync
    assert [spec.key for spec in controller.controller_select_specs] == ["emons_sleep_timer"]


@pytest.mark.parametrize(("option", "timer"), [("off", "00 00 00 a7"), ("30", "07 08 98"), ("35", "08 34 6b")])
async def test_sleep_timer_sends_the_clock_then_the_chosen_minutes(runtime, monkeypatch, option, timer):
    from datetime import datetime

    from custom_components.adjustable_bed.beds import emons

    # A Friday at 15:03:31, as in the app's sleep timer vectors.
    monkeypatch.setattr(emons.dt_util, "now", lambda: datetime(2026, 12, 4, 15, 3, 31))
    client, _ = receiver()
    controller = await bind(runtime, client, "m1")
    select, = controller.controller_select_specs
    await select.select_fn(controller, option)
    clock, sleep = sent(client)
    assert clock == bytes.fromhex("1d 5c a7 04 01 2b 03 ac")
    assert sleep.hex(" ").endswith(timer)


async def test_model_0_alarm_wakes_to_memory_b_with_vibration(runtime, monkeypatch):
    from datetime import datetime, timedelta

    from custom_components.adjustable_bed.alarm import AlarmRequest
    from custom_components.adjustable_bed.beds import emons

    client, _ = receiver()
    controller = await bind(runtime, client)
    capability = controller.alarm_capability
    assert capability is not None and capability.wake_actions == ("massage", "memory_1", "memory_2")
    assert capability.confirm_actions == {"memory_1", "memory_2"}
    now = datetime(2026, 11, 29) + timedelta(days=6, seconds=40327)
    monkeypatch.setattr(emons.dt_util, "now", lambda: now)
    from homeassistant.exceptions import ServiceValidationError

    with pytest.raises(ServiceValidationError, match="weekday"):
        controller.validate_alarm(AlarmRequest(enabled=True, hour=7, reference_time=now))
    with pytest.raises(ServiceValidationError, match="intensity"):
        controller.validate_alarm(AlarmRequest(
            enabled=True, weekdays=(0,), wake_action="memory_1", massage_intensity=2,
            reference_time=now,
        ))
    await controller.configure_alarm(AlarmRequest(
        enabled=True, hour=21, minute=40, weekdays=(4, 6), wake_action="memory_2",
        reference_time=now,
    ))
    # The app's sealed mode 2, memory B vector.
    assert sent(client) == [
        bytes.fromhex("1d 5c a7 02 00 9d 87 b9"), bytes.fromhex("1d 5c 8b 85 11 87 f0 ee"),
    ]


async def test_vibration_choices_survive_a_reconnect(runtime):
    client, _ = receiver()
    controller = await bind(runtime, client)
    await controller.set_massage_intensity("all", 3)
    wave = next(s for s in controller.controller_button_specs if s.key == "emons_massage_wave_2")
    await wave.press_fn(controller)
    replacement, _ = receiver()
    controller = await bind(runtime, replacement)
    await controller.set_massage_timer(30)
    assert sent(replacement) == frames(0xCB, 0x88, 0x1A, 0x73, 0xC1)


async def test_a_held_back_choice_is_not_remembered(runtime):
    client, _ = receiver()
    await bind(runtime, client)

    async def stopped(controller):
        runtime.cancel_command.set()  # A STOP arrives before the frame goes out.
        await controller.set_massage_intensity("all", 3)

    await runtime.async_execute_controller_command(stopped)
    await runtime.async_execute_controller_command(lambda c: c.set_massage_timer(10))
    assert sent(client) == frames(0xCB, 0x91, 0x1A, 0x37, 0x1A)


async def test_stop_alarm_cut_off_after_its_first_frame_leaves_massage_unknown(runtime):
    from custom_components.adjustable_bed.state_keys import MASSAGE_ACTIVE

    client, _ = receiver()
    controller = await bind(runtime, client)
    switch, = controller.controller_switch_specs
    await switch.set_fn(controller, True)
    stop = next(s for s in controller.controller_button_specs if s.key == "emons_stop_alarm")
    task = asyncio.create_task(runtime.async_execute_controller_command(stop.press_fn))

    async def cancel_after_first(_writer, data, *, response):
        task.cancel()

    client.write_gatt_char.side_effect = cancel_after_first
    with pytest.raises(asyncio.CancelledError):
        await task
    assert runtime.controller_state[MASSAGE_ACTIVE] is None


async def test_timer_cut_off_after_the_lowest_intensity_leaves_intensity_unknown(runtime):
    from custom_components.adjustable_bed.state_keys import massage_intensity

    client, _ = receiver()
    controller = await bind(runtime, client)
    await runtime.async_execute_controller_command(lambda c: c.set_massage_intensity("all", 3))
    assert runtime.controller_state[massage_intensity("all")] == 3
    task = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.set_massage_timer(20))
    )
    written = 0

    async def cancel_after_lowest(_writer, data, *, response):
        nonlocal written
        written += 1
        if written == 3:  # Off, the timer, then the lowest intensity.
            task.cancel()

    client.write_gatt_char.side_effect = cancel_after_lowest
    with pytest.raises(asyncio.CancelledError):
        await task
    assert runtime.controller_state[massage_intensity("all")] is None


async def test_alarm_is_admitted_after_the_clock(runtime):
    from datetime import datetime

    from custom_components.adjustable_bed.alarm import ALARM_WRITE_ADMISSION, AlarmRequest

    client, _ = receiver()
    controller = await bind(runtime, client)

    class Stopped(Exception):
        pass

    def stopped():
        raise Stopped

    with ALARM_WRITE_ADMISSION.set(stopped), pytest.raises(Stopped):
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=7, weekdays=(0,), wake_action="massage",
            reference_time=datetime(2026, 12, 6, 6, 0),
        ))
    clock, = sent(client)
    assert clock[2] == 0xA7
