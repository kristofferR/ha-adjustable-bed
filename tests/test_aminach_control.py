"""Frozen Aminach Control 1.0.1 SJRN vectors through setup and runtime."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from aioesphomeapi import BluetoothProxyFeature
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, coordinator_connection
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.beds.richmat.aminach_control import (
    LIGHT_AVAILABLE,
    AminachControlController,
)
from custom_components.adjustable_bed.bluetooth_transport import TransportClass
from custom_components.adjustable_bed.codec.richmat import TRANSPORTS
from custom_components.adjustable_bed.command_scheduler import CommandOutcome
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import (
    detect_bed_type_detailed,
    get_bed_type_options,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles.aminach_control import SJRN
from custom_components.adjustable_bed.services import async_register_services
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate

ADDRESS = "AA:BB:CC:DD:EE:32"
TYPE = const.BED_TYPE_AMINACH_CONTROL
PROXY = "proxy"

# Frozen outbound bytes in startup, head up, head down, Flat, lamp order.
P1 = ("00", "01", "01", "24", "6e", "25", "6e", "31", "3c")
P2 = (
    "6e02010071",
    "6e08010178",
    "6e0a000179",
    "6e01002493",
    "6e01006edd",
    "6e01002594",
    "6e01006edd",
    "6e010031a0",
    "6e01003cab",
)

# Service, writer and catalog notify from the APK's six route records.
FROZEN_GATT = {
    "n1": (
        "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
        "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
        "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
    ),
    "w1": (
        "0000fee9-0000-1000-8000-00805f9b34fb",
        "d44bc439-abfd-45a2-b575-925416129600",
        "d44bc439-abfd-45a2-b575-925416129601",
    ),
    "w2": (
        "0000fee9-0000-1000-8000-00805f9b34bb",
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    "w3": (
        "0000ffe0-0000-1000-8000-00805f9b34fb",
        "0000ffe2-0000-1000-8000-00805f9b34fb",
        "0000ffe1-0000-1000-8000-00805f9b34fb",
    ),
    "w4": (
        "0000fff0-0000-1000-8000-00805f9b34fb",
        "0000fff2-0000-1000-8000-00805f9b34fb",
        "0000fff1-0000-1000-8000-00805f9b34fb",
    ),
    "w5": (
        "0000e0ff-3c17-d293-8e48-14fe2e4da212",
        "00000002-3c17-d293-8e48-14fe2e4da212",
        "00000003-3c17-d293-8e48-14fe2e4da212",
    ),
}


def receiver(transport="n1", *, response=False):
    route = TRANSPORTS[transport]
    tx = SimpleNamespace(uuid=route.write_uuid, handle=1, properties=["write"])
    if not response:
        tx.properties.append("write-without-response")
    first_rx = SimpleNamespace(
        uuid="11111111-1111-1111-1111-111111111111", handle=2, properties=["notify"]
    )
    catalog_rx = SimpleNamespace(uuid=route.notify_uuid, handle=3, properties=["notify"])
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=[
            SimpleNamespace(uuid=route.service_uuid, characteristics=[tx, first_rx, catalog_rx])
        ],
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


def create(client):
    coordinator = MagicMock(client=client, cancel_command=asyncio.Event(), position_started_at=None)
    controller = AminachControlController(coordinator)
    return coordinator, controller


def proxy_receiver(transport="n1", *, source=PROXY):
    client = receiver(transport)
    client._connected_scanner = SimpleNamespace(source=source)
    client._backend = Mock(spec=ESPHomeClient)
    client._backend._feature_flags = (
        BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
    )
    client.clear_cache = AsyncMock(return_value=True)
    return client


def make_coordinator(hass):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="SJRN",
        unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "SJRN",
            const.CONF_BED_TYPE: TYPE,
            const.CONF_MOTOR_COUNT: 1,
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    entry.add_to_hass(hass)
    return AdjustableBedCoordinator(hass, entry)


def writes(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def test_exact_route_table():
    assert set(SJRN.transports) == FROZEN_GATT.keys()
    for key, roles in FROZEN_GATT.items():
        route = TRANSPORTS[key]
        assert (route.service_uuid, route.write_uuid, route.notify_uuid) == roles
        assert route.single == (key == "n1")


@pytest.mark.parametrize("transport", SJRN.transports)
@pytest.mark.parametrize("response", [False, True])
async def test_startup_movement_and_one_shots(transport, response):
    client = receiver(transport, response=response)
    _, bed = create(client)
    session = SimpleNamespace(async_start_notify=bed.start_notify)
    records = []
    with virtual_clock() as clock:
        client.write_gatt_char.side_effect = lambda *_args, **_kwargs: records.append(clock.now)
        await bed.async_on_connect(session)
        rx = client.services[0].characteristics[1]
        assert client.start_notify.await_args.args[0] is rx
        assert records == pytest.approx([0, 0.05, 0.1])
        start = clock.now
        await bed.hold_control("aminach_control_head_up", 100)
        await bed.hold_control("aminach_control_head_down", 100)
        assert records[3:] == pytest.approx([start + 0.1, start + 0.1, start + 0.2, start + 0.2])
        await bed.preset_flat()
        await bed.lights_toggle()

    assert writes(client) == list(P1 if transport == "n1" else P2)
    tx = client.services[0].characteristics[0]
    for call in client.write_gatt_char.await_args_list:
        assert call.args[0] is tx and call.kwargs == {"response": response}
    assert [spec.key for spec in bed.motor_control_specs] == ["head"]
    assert not bed.supports_memory_presets and bed.supports_light_toggle_control


@pytest.mark.parametrize("duration_ms, frame_times", [(50, []), (350, [100, 200, 300, 350])])
async def test_finite_hold_waits_for_its_deadline(duration_ms, frame_times):
    client = receiver()
    _, bed = create(client)
    await bed.start_notify()
    times = []
    with virtual_clock() as clock:
        client.write_gatt_char.side_effect = lambda *_a, **_kw: times.append(clock.now * 1000)
        await bed.hold_control("aminach_control_head_up", duration_ms)
        assert clock.now * 1000 == pytest.approx(duration_ms)
    assert times == pytest.approx(frame_times)
    assert writes(client) == (["24", "24", "24", "6e"] if frame_times else [])


async def test_motion_failure_is_consumed_and_stop_still_runs():
    client = receiver()
    _, bed = create(client)
    await bed.start_notify()
    client.write_gatt_char.side_effect = [BleakError("write failed"), None, None]
    with virtual_clock(), pytest.raises(BleakError, match="write failed"):
        await bed.hold_control("aminach_control_head_up", 200)
    assert writes(client) == ["24", "24", "6e"]


@pytest.mark.parametrize(
    ("ending", "caller_cancelled"),
    [
        ("release", False), ("pointer_cancel", False), ("early_cancel", False),
        ("expiry", False), ("stop", False), ("replace", False), ("release_then_stop", False),
        ("stop", True), ("replace", True), ("release_then_stop", True),
    ],
)
async def test_card_lease_and_stop_through_home_assistant(hass, monkeypatch, ending, caller_cancelled):
    client = receiver()
    coordinator = make_coordinator(hass)
    bed = AminachControlController(coordinator)
    coordinator._client = client
    coordinator._controller = bed
    coordinator._link_ready = True
    await bed.start_notify()
    await async_register_services(hass)
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(coordinator, "_async_refresh_controller_auth", AsyncMock())
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_a, **_kw: ([(coordinator, "both")], []),
    )
    finish = asyncio.Event()

    async def write(_tx, data, **_kwargs):
        if data == b"\x24":
            await finish.wait()

    client.write_gatt_char.side_effect = write
    target = {"device_id": ["bed"]}
    lease = {"hold_owner": "card", "hold_generation": 1}

    async def call(service, data):
        await hass.services.async_call(const.DOMAIN, service, {**target, **data}, blocking=True)

    try:
        with virtual_clock():
            hold = asyncio.create_task(
                call(
                    "hold_control",
                    {
                        **lease,
                        "control": "aminach_control_head_up",
                        "duration": 0.35 if ending == "expiry" else 1,
                    },
                )
            )
            await asyncio.sleep(0.05 if ending == "early_cancel" else 0.35)
            assert writes(client) == ([] if ending == "early_cancel" else ["24"])
            if ending in ("release", "pointer_cancel", "early_cancel", "release_then_stop"):
                end = asyncio.create_task(
                    call(
                        "stop_all",
                        {
                            **lease,
                            "hold_cancelled": ending in ("pointer_cancel", "early_cancel"),
                        },
                    )
                )
                reason = CommandOutcome.RELEASED
            elif ending == "stop":
                end = asyncio.create_task(call("stop_all", {}))
                reason = CommandOutcome.STOPPED
            elif ending == "replace":
                end = asyncio.create_task(
                    call(
                        "timed_move",
                        {
                            "motor": "head",
                            "direction": "down",
                            "duration_ms": 100,
                        },
                    )
                )
                reason = CommandOutcome.REPLACED
            else:
                end = None
                reason = CommandOutcome.EXPIRED
            handle = coordinator.command_scheduler.active
            assert handle is not None
            # The real scheduler must have classified the gesture before BLE unblocks.
            await handle.context.cancel_event.wait()
            assert handle.context.cancel_reason == reason
            explicit_stop = None
            if ending == "release_then_stop":
                cancel_changed = handle.context.cancel_event_after(handle.context.cancel_generation)
                explicit_stop = asyncio.create_task(call("stop_all", {}))
                await cancel_changed.wait()
                assert handle.context.cancel_reason == CommandOutcome.STOPPED
            if caller_cancelled:
                caller_changed = handle.context.cancel_event_after(handle.context.cancel_generation)
                hold.cancel()
                await caller_changed.wait()
                assert handle.context.cancel_reason == CommandOutcome.CALLER_CANCELLED
            finish.set()
            if caller_cancelled:
                with pytest.raises(asyncio.CancelledError):
                    await hold
            else:
                await hold
            if end is not None:
                await end
            if explicit_stop is not None:
                await explicit_stop
    finally:
        finish.set()
        await coordinator.async_shutdown()
    if ending in ("release", "pointer_cancel", "expiry"):
        assert writes(client) == ["24", "24", "24", "6e"]
    elif ending == "early_cancel":
        assert writes(client) == []
    elif ending == "replace":
        assert writes(client) == ["24", "6e", "25", "6e"]
    else:
        assert writes(client) == ["24", "6e", "47", "6e"]


async def test_notifications_and_old_gesture_do_not_cross_connections():
    client = receiver()
    replacement = receiver("w1")
    coordinator, bed = create(client)
    await bed.start_notify()
    rx, callback = client.start_notify.await_args.args
    callback(rx, bytearray.fromhex("6e090100786e0e00037f6e23a06e9f"))
    assert bed.protocol_diagnostics == {
        "capability_replies": ["clock_available", "light_available"]
    }
    (light_sensor,) = bed.controller_state_binary_sensor_specs
    assert light_sensor.state_key == LIGHT_AVAILABLE
    assert not light_sensor.entity_registry_enabled_default
    coordinator.handle_controller_state_update.assert_called_once_with(LIGHT_AVAILABLE, True)
    finish = asyncio.Event()

    async def write(_tx, _data, **_kwargs):
        await finish.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        hold = asyncio.create_task(bed.hold_control("aminach_control_head_up", 1000))
        await asyncio.sleep(0.25)
        client.is_connected = False
        bed.on_disconnect()
        coordinator.client = replacement
        await bed.start_notify()
        callback(rx, bytearray.fromhex("6e09010078"))
        finish.set()
        await hold
    assert bed.protocol_diagnostics == {"capability_replies": []}
    coordinator.handle_controller_state_update.assert_called_with(LIGHT_AVAILABLE, None)
    assert writes(client) == ["24"]
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("problem", ["mixed", "no_writer", "no_notify"])
async def test_invalid_gatt_never_subscribes_or_writes(problem):
    client = receiver()
    if problem == "mixed":
        client.services.extend(receiver("w1").services)
    elif problem == "no_writer":
        client.services[0].characteristics[0].properties = ["write-without-response"]
    else:
        client.services[0].characteristics = client.services[0].characteristics[:1]
    _, bed = create(client)
    with pytest.raises(BedNotConnectedError) as err:
        await bed.async_on_connect(SimpleNamespace(async_start_notify=bed.start_notify))
    assert err.value.translation_key == "aminach_control_gatt_route"
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


def test_detection_offers_an_explicit_candidate():
    def detect(name, local_name):
        return detect_bed_type_detailed(
            SimpleNamespace(
                name=name,
                address=ADDRESS,
                service_uuids=[],
                manufacturer_data={},
                advertisement=SimpleNamespace(local_name=local_name, platform_data=(object(),)),
            )
        )

    matched = detect("vendor-SJRN-42", "vendor-SJRN-42")
    assert matched.bed_type == TYPE and matched.confidence < 0.7
    assert detect("SJRN", None).bed_type != TYPE
    assert detect("vendor-sjrn-42", "vendor-sjrn-42").bed_type != TYPE
    assert {"label": "Aminach Control app", "value": TYPE} in get_bed_type_options()


def test_shared_scan_hint_keeps_an_existing_richmat_recommendation(monkeypatch):
    from custom_components.adjustable_bed import profile_recommendations
    from tests.test_atlas_lift import packet_info

    data = {const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT, const.CONF_RICHMAT_REMOTE: "LP-QRRM"}
    name = "QRRM106475"
    info = packet_info(name, name)
    result = profile_recommendations.recommend_profile(data, info, {})
    detection = detect_bed_type_detailed(info)
    assert detection.ambiguous_types is not None
    detection.ambiguous_types.remove(TYPE)
    detection.signals.remove(f"name:{TYPE}_app_candidate")
    monkeypatch.setattr(
        profile_recommendations, "detect_bed_type_detailed", lambda _info: detection,
    )
    assert result == profile_recommendations.recommend_profile(data, info, {})


@pytest.mark.parametrize("mixed", [True, False])
async def test_setup_probe_only_checks_the_table(hass, monkeypatch, mixed):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    evidence, device = _fresh_gate("hci0", -55)
    client = receiver("w2")
    if mixed:
        client.services.extend(receiver().services)
    monkeypatch.setattr(
        config_flow, "async_gate_connection", lambda *args, **kw: (evidence, device)
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    read = AsyncMock()
    monkeypatch.setattr(config_flow, "read_ble_device_info", read)
    report = await flow._probe_capabilities(ADDRESS, "auto", TYPE)
    assert report.connected is not mixed, report.error
    assert report.aminach_control_route_valid is not mixed
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    read.assert_not_awaited()


async def test_setup_cannot_finish_without_the_route_check(hass):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    data = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: TYPE}
    result = await flow._async_create_selected_app_entry(title="Aminach Control", data=data)
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "aminach_control_verification_required"


@pytest.mark.parametrize("mixed", [True, False])
async def test_reconfigure_requires_one_complete_route(
    hass, enable_custom_integrations, monkeypatch, mixed
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Existing bed",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Existing bed", const.CONF_BED_TYPE: "linak"},
    )
    entry.add_to_hass(hass)
    previous = dict(entry.data)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
    assert result["step_id"] == "reconfigure_bed_type"
    evidence, device = _fresh_gate(PROXY, -55, TransportClass.PROXY)
    cached = proxy_receiver()
    client = proxy_receiver()
    if mixed:
        client.services.extend(receiver("w1").services)
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device))
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    connect = AsyncMock(side_effect=(cached, client))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: TYPE})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_check_failed" if mixed else "migration_confirm")
    assert dict(entry.data) == previous
    cached.clear_cache.assert_awaited_once()
    assert connect.await_count == 2
    assert all(call.kwargs["use_services_cache"] is False for call in connect.await_args_list)
    cached.write_gatt_char.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("phase", ["setup", "runtime"])
@pytest.mark.parametrize("rerouted", [False, True])
async def test_fresh_proxy_table_owns_admission(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, phase, rerouted
):
    cached = proxy_receiver("n1")
    fresh = proxy_receiver("w2", source="other" if rerouted else PROXY)
    evidence, device = _fresh_gate(PROXY, -55, TransportClass.PROXY)
    device.address, device.name = ADDRESS, "SJRN"
    if phase == "setup":
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        monkeypatch.setattr(
            config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device)
        )
        monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
        connect = AsyncMock(side_effect=(cached, fresh))
        monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
        report = await flow._probe_capabilities(ADDRESS, "auto", TYPE)
        assert report.aminach_control_route_valid is not rerouted, report.error
        assert report.connected is not rerouted
    else:
        coordinator = make_coordinator(hass)
        coordinator._max_retries = 1
        connect = mock_establish_connection
        connect.side_effect = (cached, fresh)
        monkeypatch.setattr(
            coordinator_connection, "async_check_advertisement", lambda *_a, **_kw: evidence
        )
        monkeypatch.setattr(
            coordinator_connection,
            "select_adapter",
            AsyncMock(return_value=AdapterSelectionResult(device, PROXY, -55, True, [PROXY])),
        )
        monkeypatch.setattr(coordinator_connection, "discover_services", AsyncMock())
        monkeypatch.setattr(
            coordinator_connection, "read_ble_device_info", AsyncMock(return_value=(None, None))
        )
        try:
            with virtual_clock():
                assert await coordinator.async_connect() is not rerouted
        finally:
            await coordinator.async_shutdown()
    cached.clear_cache.assert_awaited_once()
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    assert connect.await_count == 2
    assert all(call.kwargs["use_services_cache"] is False for call in connect.await_args_list)
    if phase == "runtime" and not rerouted:
        assert writes(fresh) == list(P2[:3])
    else:
        fresh.write_gatt_char.assert_not_awaited()
