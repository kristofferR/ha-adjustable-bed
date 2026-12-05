"""Smart Zone Bed frozen vectors and explicitly qualified runtime."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
import voluptuous as vol
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds import smart_zone_bed as runtime
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.codec import smart_zone_bed as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_SMART_ZONE_BED,
    CONF_BED_TYPE,
    CONF_PRODUCT_TYPE,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import smart_zone_bed as app
from tests.hold_lease_wire import virtual_clock
from tests.smart_zone_bed_vectors import RX, TX
from tests.test_tsi_rfp import Table

ADDRESS = "AA:BB:CC:DD:EE:FF"
RET, RBD = (b"".join(chunks) for _, chunks in RX[:2])


@pytest.mark.parametrize("name,kind,verb,selector,expected", TX, ids=[v[0] for v in TX])
def test_frozen_commands(name, kind, verb, selector, expected):
    if kind == "fixed":
        actual = {"STOP": codec.STOP, "STATUS": codec.STATUS_QUERY}[verb]
    elif kind == "side":
        actual = codec.side_frame(codec.SideCommand[verb], cast(codec.SideSelector, selector))
    elif kind == "6zone":
        zone = next(zone for zone in app.MODELS["6ZONE"].zones if zone.key == selector)
        actual = codec.channel_frame(codec.ChannelCommand[verb], zone.channel)
    else:
        channel = cast(codec.Channel, int(selector))
        actual = codec.channel_frame(codec.ChannelCommand[verb], channel)
    assert actual == expected, name


@pytest.mark.parametrize("name,chunks", RX, ids=[v[0] for v in RX])
def test_frozen_notifications(name, chunks):
    ret = codec.PressureStatus((1, 0), 60, (30, 32), (34, 35))
    expected = {
        "RX-RET-SP": ret,
        "RX-RET-SP2-13": codec.ExtendedRetStatus(ret, (36, 37), (4660, 22136), None, None),
        "RX-RET-SP2-14": codec.ExtendedRetStatus(ret, (36, 37), (4660, 22136), -1, None),
        "RX-RET-SP2-16": codec.ExtendedRetStatus(ret, (36, 37), (4660, 22136), 0, (40, 41)),
        "RX-ID": codec.PumpId("ABC123"),
        "RX-MCNT": codec.MovementCount(123),
        "RX-TIME": codec.PumpTime("2026-12-01 09:24:35"),
        "RX-RBD-SP": codec.PressureStatus((4, -128), 60, (30, 32, 33, 34), (35, 36, 37, 38)),
    }.get(name)
    stream = codec.StatusStream()
    assert [stream.feed(chunk) for chunk in chunks] == [None] * (len(chunks) - 1) + [expected]


def test_malformed_stream_recovers_at_the_next_frame():
    stream = codec.StatusStream()
    for frame in (
        RET.replace(b"1E", b"1G"), RET.replace(b"1E", b"1e"),
        RET[:-1] + b"\r\n", RET + RET, RET[:-1] + b"\x00\n",
        RET.replace(b">SP>", b">XSP>"),
    ):
        assert stream.feed(frame) is None
    assert stream.feed(b"x" * 100) is None
    assert stream.feed(RET) is None
    status = stream.feed(RET)
    assert status is not None and status.pressures == (30, 32)
    status = codec.parse_status(RET.replace(b"3C", b"00"))
    assert status is not None and status.maximum == 0


def _client(name="6ZONE-123", write=("write", "write-without-response", "notify")):
    first, second = app.NOTIFIERS
    roles = [
        SimpleNamespace(
            uuid=uuid, properties=properties, handle=handle,
            descriptors=[SimpleNamespace(uuid=app.CCCD, characteristic_handle=handle)],
        )
        for uuid, properties, handle in ((second, write, 2), (first, ("notify",), 4))
    ]
    return SimpleNamespace(
        name=name, address=ADDRESS, is_connected=True,
        services=Table([SimpleNamespace(uuid=app.SERVICE, characteristics=roles)]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(),
    )


def _coordinator(client, model="6ZONE"):
    return Mock(
        spec=AdjustableBedCoordinator, client=client, address=ADDRESS,
        connection_generation=1, cancel_command=asyncio.Event(),
        entry=SimpleNamespace(data={CONF_PRODUCT_TYPE: model}, options={}),
    )


def _notify(client, packet, index=0):
    char, callback = client.start_notify.await_args_list[index].args
    callback(char, bytearray(packet))


def _writes(client):
    return [(call.args[1], call.kwargs["response"]) for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("name", ["2ZONE", "iZONE", "6ZONE"])
async def test_factory_requires_exact_explicit_model_prefix(hass, name):
    client = _client(name + "-123")
    coordinator = _coordinator(client, name)
    coordinator.hass = hass
    advert = SimpleNamespace(
        name=client.name, address=ADDRESS, service_uuids=[app.SERVICE], manufacturer_data={},
    )
    detection = detect_bed_type_detailed(advert)
    assert detection.bed_type == BED_TYPE_SMART_ZONE_BED
    assert config_flow._confident_auto_detect(detection) is None
    advert.name = client.name.swapcase()
    assert detect_bed_type_detailed(advert).bed_type != BED_TYPE_SMART_ZONE_BED
    assert standalone_only_app(BED_TYPE_SMART_ZONE_BED) == "Smart Zone Bed"
    controller = await create_controller(
        coordinator, BED_TYPE_SMART_ZONE_BED, None, client, device_name=client.name,
    )
    assert controller.model.name == name
    for wrong_name in (name.swapcase(), "X" + name, None):
        with pytest.raises(BedNotConnectedError):
            await create_controller(
                coordinator, BED_TYPE_SMART_ZONE_BED, None, client, device_name=wrong_name,
            )
    coordinator.entry.data.clear()
    with pytest.raises(BedNotConnectedError):
        await create_controller(coordinator, BED_TYPE_SMART_ZONE_BED, None, None)


async def test_setup_checks_the_model_and_gatt_without_writes(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    client = _client()
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, client))
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    check = await flow._probe_capabilities(
        ADDRESS, "auto", BED_TYPE_SMART_ZONE_BED, smart_zone_model="iZONE",
    )
    assert not check.connected and check.smart_zone_bed_error == runtime.RECEIVER_ERROR
    connect.assert_not_awaited()
    check = await flow._probe_capabilities(
        ADDRESS, "auto", BED_TYPE_SMART_ZONE_BED, smart_zone_model="6ZONE",
    )
    assert check.connected and check.writable_count == 1, check.error
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_setup_requires_model_and_failed_verification_cannot_finish(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_SMART_ZONE_BED}
    form = await flow.async_step_profile_questions()
    assert form["step_id"] == "profile_questions"
    schema = form.get("data_schema")
    assert schema is not None
    with pytest.raises(vol.Invalid, match="required key"):
        schema({})
    flow._pending_entry = {**flow._manual_data, CONF_PRODUCT_TYPE: "6ZONE"}
    flow.async_begin_operation()
    from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(smart_zone_bed_error=runtime.GATT_ERROR),
    )
    create = AsyncMock()
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    result = await flow.async_step_verify_connection()
    assert result["type"] == FlowResultType.FORM
    result = await flow.async_step_verify_connection({"action": "finish"})
    assert result["type"] == FlowResultType.FORM
    create.assert_not_awaited()


@pytest.mark.parametrize("properties,response", [(("write",), True), (("write-without-response",), False),
                                                  (("write", "write-without-response"), False)])
async def test_poll_uses_android_write_mode(properties, response):
    client = _client(write=properties)
    controller = runtime.SmartZoneBedController(_coordinator(client), app.MODELS["6ZONE"])
    await controller.start_notify()
    client.write_gatt_char.assert_not_awaited()
    await controller.async_refresh_diagnostics()
    assert _writes(client) == [(b"R>SP\n", response)]
    assert client.write_gatt_char.await_args.args[0].uuid == app.WRITE


async def test_subscription_order_fallback_and_qualified_roles():
    client = _client()
    client.start_notify.side_effect = [BleakError("FFE2 rejected"), None]
    controller = runtime.SmartZoneBedController(_coordinator(client), app.MODELS["6ZONE"])
    await controller.start_notify()
    assert [call.args[0].uuid for call in client.start_notify.await_args_list] == list(app.NOTIFIERS)
    _notify(client, RBD, 0)
    assert controller.protocol_diagnostics["pressure_status"] is None
    _notify(client, RBD, 1)
    assert controller.protocol_diagnostics["status_source"] == app.WRITE
    await controller.stop_notify()
    assert controller.protocol_diagnostics["pressure_status"] is None
    client.stop_notify.assert_awaited_once()

    client.services[0].characteristics.append(client.services[0].characteristics[0])
    with pytest.raises(BedNotConnectedError):
        runtime.select_roles(client, ADDRESS)
    client.write_gatt_char.assert_not_awaited()


async def test_status_boundaries_scope_and_expiry(monkeypatch):
    monkeypatch.setattr(runtime, "_STATUS_EXPIRY", 0)
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.SmartZoneBedController(coordinator, app.MODELS["6ZONE"])
    await controller.start_notify()
    coordinator.handle_controller_state_updates.reset_mock()
    _notify(client, RBD[:12], 0)
    _notify(client, RBD[12:], 1)
    assert controller.protocol_diagnostics["pressure_status"] is None
    _notify(client, RBD[12:], 0)
    assert controller.protocol_diagnostics["status_source"] == app.NOTIFIERS[0]
    updates = {
        update.key: update.value for update in coordinator.handle_controller_state_updates.call_args.args
    }
    assert [updates[runtime.PRESSURE_KEYS[zone.key]] for zone in app.MODELS["6ZONE"].zones] == [
        50, 53, 55, 56,
    ]
    assert updates[runtime.PUMP_ACTIVITY] == "idle"
    _notify(client, RX[2][1][0], 0)
    assert controller.protocol_diagnostics["extended_ret_status"] is not None
    _notify(client, RET, 0)
    assert controller.protocol_diagnostics["status_source"] == app.NOTIFIERS[0]
    assert controller.protocol_diagnostics["pressure_status"]["pressures"] == (30, 32, 33, 34)
    assert coordinator.handle_controller_state_updates.call_count == 1
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert controller.protocol_diagnostics["pressure_status"] is None
    controller.on_disconnect()
    assert controller.protocol_diagnostics["extended_ret_status"] is None
    _notify(client, RBD, 0)
    assert controller.protocol_diagnostics["pressure_status"] is None


async def test_adjustment_cancellation_releases_once_and_side_actions_keep_scope():
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.SmartZoneBedController(coordinator, app.MODELS["6ZONE"])
    await controller.start_notify()
    submitted = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == b"C>EXCAPE>3\n":
            submitted.set()

    client.write_gatt_char.side_effect = write
    task = asyncio.create_task(controller.hold_control("decrease_right_lumbar_pressure", 500))
    await submitted.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _writes(client) == [(b"C>EXCAPE>3\n", False), (b"C>STOPN\n", False)]

    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    await buttons["smart_zone_bed_auto_fill_left"].press_fn(controller)
    await buttons["smart_zone_bed_recall_right"].press_fn(controller)
    save = buttons["smart_zone_bed_save_right"]
    assert save.enforce_confirmation and save.hold is None
    assert save.confirmed_press_fn is not None
    await save.confirmed_press_fn(controller)
    assert _writes(client)[2:] == [(frame, False) for frame in (b"C>FILL>C0\n", b"C>MEMORY>C1\n", b"C>MEM_S>C1\n")]


async def test_home_assistant_exposes_the_selected_zones_and_side_actions(
    hass, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, enable_custom_integrations, mock_config_entry_data,
):
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.const import DOMAIN
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = _client()
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    mock_async_ble_device_from_address.return_value.name = client.name
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Smart Zone Bed",
        unique_id=ADDRESS,
        version=config_flow.AdjustableBedConfigFlow.VERSION,
        minor_version=config_flow.AdjustableBedConfigFlow.MINOR_VERSION,
        data={
            **mock_config_entry_data, CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_SMART_ZONE_BED,
            CONF_PRODUCT_TYPE: "6ZONE",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    assert coordinator.client is client

    registry = er.async_get(hass)
    entries = {
        item.unique_id.removeprefix(f"{ADDRESS}_"): item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    pressure = entries["smart_zone_bed_right_lumbar_pressure"]
    increase = entries["smart_zone_bed_increase_right_lumbar_pressure"]
    assert pressure.disabled_by is None and increase.disabled_by is None
    assert hass.states.get(increase.entity_id).attributes["held_control"] == "increase_right_lumbar_pressure"
    assert "release_held_control" in entries
    for zone in app.MODELS["6ZONE"].zones:
        assert f"smart_zone_bed_select_{zone.key}" not in entries
        target = entries[str(runtime.TARGET_KEYS[zone.key])]
        assert target.disabled_by is er.RegistryEntryDisabler.INTEGRATION

    _notify(client, RBD)
    await hass.async_block_till_done()
    assert hass.states.get(pressure.entity_id).state == "56"
    await hass.services.async_call(
        "button", "press",
        {"entity_id": entries["smart_zone_bed_auto_fill_right"].entity_id}, blocking=True,
    )
    assert (b"C>FILL>C1\n", False) in _writes(client)
    press = entries["smart_zone_bed_increase_right_head_feet_pressure"]
    release = entries["release_held_control"]
    assert hass.states.get(press.entity_id).attributes["hold_release_button_key"] == "release_held_control"
    assert not coordinator.controller.supports_stop_all
    assert "stop" not in entries
    moving = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == b"C>FILL>2\n":
            moving.set()

    client.write_gatt_char.side_effect = write
    hold = asyncio.create_task(hass.services.async_call(
        DOMAIN, "hold_control",
        {"device_id": press.device_id, "control": "increase_right_head_feet_pressure",
         "duration": 2},
        blocking=True,
    ))
    async with asyncio.timeout(5):
        await moving.wait()
        for _ in range(2):
            await hass.services.async_call(
                "button", "press", {"entity_id": release.entity_id}, blocking=True,
            )
        await hold
    assert _writes(client).count((b"C>STOPN\n", False)) == 1

    moving.clear()
    lease = {"device_id": press.device_id, "hold_owner": "smart-zone-card", "hold_generation": 1}
    held = asyncio.create_task(hass.services.async_call(
        DOMAIN, "hold_control",
        {**lease, "control": "increase_right_head_feet_pressure", "duration": 0.75},
        blocking=True,
    ))
    async with asyncio.timeout(5):
        await moving.wait()
        for _ in range(2):
            await hass.services.async_call(DOMAIN, "stop_all", lease, blocking=True)
        await held
    assert _writes(client).count((b"C>STOPN\n", False)) == 2
    assert mock_establish_connection.await_count == 1
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_pending_release_never_moves_to_a_replacement_connection():
    client = _client()
    replacement = _client()
    coordinator = _coordinator(client)
    controller = runtime.SmartZoneBedController(coordinator, app.MODELS["6ZONE"])
    await controller.start_notify()
    submitted = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == b"C>FILL>2\n":
            submitted.set()
            await asyncio.sleep(0)

    client.write_gatt_char.side_effect = write
    task = asyncio.create_task(controller.hold_control("increase_right_head_feet_pressure", 500))
    await submitted.wait()
    coordinator.client = replacement
    coordinator.connection_generation += 1
    controller.on_disconnect()
    await controller.start_notify()
    task.cancel()
    with pytest.raises((asyncio.CancelledError, BedNotConnectedError)):
        await task
    assert _writes(client) == [(b"C>FILL>2\n", False)]
    replacement.write_gatt_char.assert_not_awaited()


async def test_held_poll_cancels_before_original_link_release():
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.SmartZoneBedController(coordinator, app.MODELS["6ZONE"])
    await controller.start_notify()
    poll_started = asyncio.Event()
    poll_cancelled = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == b"R>SP\n":
            poll_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                poll_cancelled.set()
        if frame == b"C>STOPN\n":
            assert poll_cancelled.is_set()

    client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        task = asyncio.create_task(controller.hold_control("increase_left_lumbar_pressure", 2000))
        async with asyncio.timeout(4):
            await poll_started.wait()
            assert clock.time() == pytest.approx(0.4)
            coordinator.cancel_command.set()
            await task
        assert clock.time() == pytest.approx(0.4)
    assert _writes(client) == [(frame, False) for frame in (b"C>FILL>1\n", b"R>SP\n", b"C>STOPN\n")]


@pytest.mark.parametrize("model,frame,channel,target", [
    ("6ZONE", b"RBD>SP>090D3C1E20212223242526\n", "left_head_feet", 58),
    ("6ZONE", b"RBD>SP>020D3C1E20212223242526\n", "left_lumbar", 60),
    ("6ZONE", b"RBD>SP>040D3C1E20212223242526\n", "right_head_feet", 61),
    ("6ZONE", b"RBD>SP>080D3C1E20212223242526\n", "right_lumbar", 63),
    ("6ZONE", b"RBD>SP>060D3C1E20212223242526\n", "left_head_feet", 58),
    ("iZONE", b"RET>SP2>010D3C1E202223242512345678\n", "left_lumbar", 56),
])
async def test_live_pressure_activity_memory_target_and_passive_fields(model, frame, channel, target):
    client = _client()
    coordinator = _coordinator(client, model)
    controller = runtime.SmartZoneBedController(coordinator, app.MODELS[model])
    await controller.start_notify()

    def state():
        return {
            update.key: update.value
            for call in coordinator.handle_controller_state_updates.call_args_list
            for update in call.args
        }

    _notify(client, frame)
    assert state()[runtime.PUMP_ACTIVITY] == "inflating"
    zones = app.MODELS[model].zones
    assert tuple(state()[runtime.PRESSURE_KEYS[zone.key]] for zone in zones) == (
        (50, 53, 55, 56) if model == "6ZONE" else (50, 53)
    )
    assert {
        zone.key: state()[runtime.TARGET_KEYS[zone.key]] for zone in zones
    } == {zone.key: target if zone.key == channel else None for zone in zones}
    original = state()
    other = RET if model == "6ZONE" else RBD
    _notify(client, other)
    assert state() == original
    _notify(client, frame.replace(b"3C", b"00"))
    assert state()[runtime.PRESSURE_KEYS[channel]] is None
    assert state()[runtime.TARGET_KEYS[channel]] is None
    _notify(client, b"RBD>I")
    _notify(client, b"D>ABC123\n")
    _notify(client, b"RET>MCNT>123\n")
    _notify(client, b"RET>TIME_SYS>20261201092435\n")
    assert state()[runtime.PUMP_ID] == "ABC123"
    assert state()[runtime.MOVEMENT_COUNT] == 123
    assert state()[runtime.PUMP_TIME] == "2026-12-01 09:24:35"
    controller.on_disconnect()
    assert state()[runtime.PUMP_ID] is None
    assert state()[runtime.MOVEMENT_COUNT] is None
    assert state()[runtime.PUMP_TIME] is None


def test_rbd_sp2_with_the_apks_internal_lf_never_parses_as_status():
    frame = RX[5][1][0]
    seam = 8 + 22
    malformed = frame[:seam] + b"\n" + frame[seam + 1:]
    stream = codec.StatusStream()
    assert stream.feed(malformed) is None
    assert stream.feed(malformed[:seam + 1]) is None
    assert stream.feed(malformed[seam + 1:]) is None
    assert stream.feed(RBD) == codec.parse_status(RBD)


@pytest.mark.parametrize("configured", [False, True])
async def test_diagnostics_redact_pump_id_and_its_raw_fragments(hass, caplog, configured):
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
    from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data

    coordinator = SimpleNamespace(bed_type=BED_TYPE_SMART_ZONE_BED) if configured else None
    runner = BLEDiagnosticRunner(hass, ADDRESS, coordinator=coordinator)
    if not configured:
        runner._advertisement_snapshots = [(SimpleNamespace(name="iZONE-123"), True)]
    with caplog.at_level("DEBUG"):
        runner._raw_notify_callback(app.WRITE, b"RET>ID>AB")
        runner._raw_notify_callback(app.NOTIFIERS[0], b"C123\n")
        runner._raw_notify_callback(app.WRITE, RBD)
        await asyncio.gather(*runner._background_tasks)
    assert [record.data_hex for record in runner._notifications] == [
        b"RET>ID>\x00\x00".hex(), (bytes(4) + b"\n").hex(), RBD.hex(),
    ]
    assert "433132330a" not in str(runner._build_notification_summary())
    assert "433132330a" not in caplog.text
    assert redact_data({runtime.PUMP_ID: "ABC123"})[runtime.PUMP_ID] == REDACTED
    assert redact_bundle({runtime.PUMP_ID: "ABC123"})[runtime.PUMP_ID] == REDACTED


@pytest.mark.parametrize("rerouted", [False, True])
async def test_runtime_refreshes_gatt_on_actual_esphome_path(
    hass, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, rerouted,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.const import DOMAIN

    stale, fresh = _client(), _client()
    for client in (stale, fresh):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = int(
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client._connected_scanner = SimpleNamespace(source="actual-proxy")
        client.clear_cache = AsyncMock(return_value=True)
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
    if rerouted:
        fresh._connected_scanner.source = "different-proxy"
    mock_establish_connection.side_effect = [stale, fresh]
    device = mock_async_ble_device_from_address.return_value
    device.name = "6ZONE-123"
    device.details = {"source": "planned-proxy"}
    entry = MockConfigEntry(domain=DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_SMART_ZONE_BED, CONF_PRODUCT_TYPE: "6ZONE",
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    try:
        assert await coordinator.async_connect() is not rerouted
        stale.clear_cache.assert_awaited_once()
        stale.start_notify.assert_not_awaited()
        assert all(not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list)
        if rerouted:
            fresh.start_notify.assert_not_awaited()
        else:
            assert fresh.start_notify.await_count == 2
    finally:
        await coordinator.async_shutdown()


async def test_finite_hold_polls_on_each_tick_until_release():
    client = _client()
    controller = runtime.SmartZoneBedController(_coordinator(client), app.MODELS["2ZONE"])
    await controller.start_notify()
    events = []
    with virtual_clock() as clock:
        def write(_char, frame, *, response):
            events.append((round(clock.time() * 1000), frame))

        client.write_gatt_char.side_effect = write
        await controller.hold_control("increase_left_pressure", 1300)
        await controller.stop_all()

    assert events == [
        (0, b"C>FILL>0\n"), (400, b"R>SP\n"), (800, b"R>SP\n"),
        (1200, b"R>SP\n"), (1300, b"C>STOPN\n"),
    ]


async def test_unnamed_raw_address_redacts_fragmented_pump_ids_only(hass, caplog):
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner

    runner = BLEDiagnosticRunner(hass, ADDRESS)
    first, second = app.NOTIFIERS
    capture = (
        (first, b"RET>I", bytes(5)),
        (second, b"OTHER\n", bytes(5) + b"\n"),
        (first, b"D>ABC", b"D>\x00\x00\x00"),
        (first, b"123\n", b"\x00\x00\x00\n"),
        (first, RET, RET),
        (first, b"R", b"\x00"),
        (first, b"RBD>ID>SECRET", b"RBD>ID>" + bytes(6)),
        (second, b"TAIL\n", bytes(4) + b"\n"),
        (first, b"UNFRAMED\n", bytes(8) + b"\n"),
        (second, RBD, RBD),
    )
    with caplog.at_level("DEBUG"):
        for characteristic, chunk, _ in capture:
            await runner._handle_notification(characteristic, chunk)
    assert [row.data_hex for row in runner._notifications] == [safe.hex() for _, _, safe in capture]
    summary = runner._build_notification_summary()
    for original in (b"D>ABC", b"123\n", b"RBD>ID>SECRET", b"TAIL\n", b"UNFRAMED\n"):
        assert original.hex() not in str(summary)
        assert original.hex() not in caplog.text


@pytest.mark.parametrize("prefix", [b"RET>", b"RBD>"])
@pytest.mark.parametrize("style", [b"ID", b"DEVICE_ID", b"LONG_" * 256 + b"ID"])
def test_pump_id_redactor_masks_every_fragment_split_across_notifiers(prefix, style):
    first, second = app.NOTIFIERS
    header = prefix + style + b">"
    # Even a valid-looking pressure reply can be an ID continuation when it
    # arrives before the open record's boundary.
    value = RET[:-1]
    wire = header + value + b"\n"
    expected_body = bytes(len(value)) + b"\n"
    for cut in range(1, len(wire)):
        redactor = codec.PumpIdRedactor(app.NOTIFIERS)
        masked = redactor.redact(first, wire[:cut]) + redactor.redact(second, wire[cut:])
        assert len(masked) == len(wire)
        assert masked[len(header):] == expected_body
        assert redactor.redact(first, RET) == RET
        assert redactor.redact(second, RBD) == RBD


def test_pump_id_redactor_preserves_known_public_replies_and_tracks_padding():
    first, second = app.NOTIFIERS
    redactor = codec.PumpIdRedactor(app.NOTIFIERS)
    for frame in (b"RET>MCNT>123\n", b"RBD>TIME_SYS>20261201092435\n", b"\xff\x00\x01"):
        assert redactor.redact(first, frame) == frame
    header = b"RET>DEVICE_\0pad"
    assert redactor.redact(first, header) == bytes(len(header))
    assert redactor.redact(second, b"ID>first\0tail") == b"ID>" + bytes(10)
    assert redactor.redact(second, b"second\n") == bytes(6) + b"\n"
    assert redactor.redact(second, RET) == RET


def test_pump_id_redactor_preserves_assembly_across_an_embedded_line_feed():
    first, second = app.NOTIFIERS
    redactor = codec.PumpIdRedactor(app.NOTIFIERS)
    header = b"RET>DEVI\nCE_ID>"
    assert redactor.redact(first, header + b"alpha\nbeta") == header + bytes(5) + b"\n" + bytes(4)
    # A pressure-shaped suffix after an internal LF still belongs to the ID.
    assert redactor.redact(second, b"gamma\n" + RET) == bytes(5) + b"\n" + bytes(len(RET) - 1) + b"\n"
    assert redactor.redact(first, RET) == RET
