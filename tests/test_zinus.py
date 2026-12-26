"""Frozen Zinus vectors and ordinary control on qualified, mocked BLE receivers."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import voluptuous as vol
from aioesphomeapi import BluetoothProxyFeature
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed import position_estimate as pe
from custom_components.adjustable_bed.beds.zinus import ZinusController, verify_receiver
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.button import ControllerActionButton, _button_entities_for
from custom_components.adjustable_bed.codec import suta, zinus_p2
from custom_components.adjustable_bed.command_scheduler import (
    CommandIntent,
    CommandKind,
    CommandOutcome,
    DeviceCommandScheduler,
    HoldLease,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_ZINUS,
    CONF_BED_TYPE,
    CONF_MOTOR_COUNT,
    CONF_PROTOCOL_VARIANT,
    CONF_ZINUS_RECEIVER,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import (
    AdjustableBedAssumedLight,
    AdjustableBedOnOffLight,
    _light_entities_for,
)
from custom_components.adjustable_bed.profiles import zinus as app
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from scripts import wire_inputs, wire_snapshot

ADDRESS = "AA:BB:CC:DD:EE:FF"
OTHER = "AA:BB:CC:DD:EE:01"
VECTORS = json.loads((Path(__file__).parent / "fixtures/zinus_vectors.json").read_text())
LAYOUTS = wire_inputs.layouts()


@pytest.mark.parametrize(("ident", "args", "expected"), VECTORS, ids=[row[0] for row in VECTORS])
def test_frozen_vectors(ident, args, expected):
    frame = bytes.fromhex(expected)
    if ident.startswith("P1-TX-"):
        if "key" in args:
            key = args["key"]
            assert suta.text(app.P1_COMMANDS[key]) == app.PROFILES[app.M666].commands[key] == frame
        else:
            assert app.massage_frame(**args) == frame
    elif ident.startswith("P2-TX-"):
        assert zinus_p2.COMMANDS[args["key"]] == frame
    else:
        assert zinus_p2.timer_indicator(frame) == args["label"]
        assert zinus_p2.timer_indicator(frame[:1]) is None
        assert zinus_p2.timer_indicator(frame + b"\0") is None
        assert zinus_p2.timer_indicator(frame * 2) is None


def _data(variant: str):
    return {
        CONF_ADDRESS: ADDRESS,
        CONF_BED_TYPE: BED_TYPE_ZINUS,
        CONF_PROTOCOL_VARIANT: variant,
        CONF_ZINUS_RECEIVER: ADDRESS,
    }


def _client(variant: str):
    layout_name = "zinus" if variant == app.M666 else f"zinus:{variant}"
    client = Mock(
        address=ADDRESS, is_connected=True, services=wire_snapshot.FakeServices(LAYOUTS[layout_name]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
    )
    service = next(iter(client.services))
    writer = next(char for char in service.characteristics if any(
        prop.startswith("write") for prop in char.properties
    ))
    notifier = next(char for char in service.characteristics if char is not writer)
    return client, writer, notifier


def _runtime(variant: str):
    client, writer, notifier = _client(variant)
    coordinator = Mock(
        spec=AdjustableBedCoordinator, client=client, address=ADDRESS, name="Zinus",
        connection_generation=1, cancel_command=asyncio.Event(),
        position_started_at=None, position_sides={},
        handle_controller_state_updates=Mock(),
    )
    profile = replace(app.PROFILES[variant], notify_delay=0)
    controller = ZinusController(coordinator, profile)
    return controller, coordinator, client, writer, notifier


@pytest.mark.parametrize("variant", [app.M666, app.B800])
def test_setup_admits_only_the_explicit_receiver_and_layout(hass, variant):
    data = _data(variant)
    profile = setup_profile_for(data)
    assert profile is not None
    assert profile.errors(data, FlowContext(hass)) == {}
    assert profile.errors({**data, CONF_ZINUS_RECEIVER: OTHER}, FlowContext(hass)) == {
        CONF_ZINUS_RECEIVER: "zinus_confirmation_required",
    }
    assert profile.errors({**data, CONF_PROTOCOL_VARIANT: "auto"}, FlowContext(hass)) == {
        CONF_PROTOCOL_VARIANT: "zinus_model_required",
    }
    assert profile.settled(data)["motor_count"] == (2 if variant == app.M666 else 4)

    flow = config_flow.AdjustableBedConfigFlow()
    flow._pending_entry = data
    check = flow._migration_probe_check()
    assert check is not None
    client, _, _ = _client(variant)
    service = next(iter(client.services))
    check(client)
    service.characteristics.reverse()
    check(client)
    assert client.write_gatt_char.await_count == 0
    assert client.start_notify.await_count == 0

    with pytest.raises(BedNotConnectedError) as exc:
        verify_receiver(client, {**data, CONF_ZINUS_RECEIVER: OTHER})

    assert exc.value.translation_key == "zinus_receiver"
    other_variant = app.M666 if variant == app.B800 else app.B800
    with pytest.raises(BedNotConnectedError) as exc:
        verify_receiver(client, _data(other_variant))
    assert exc.value.translation_key == "zinus_gatt"


@pytest.mark.parametrize("problem", ["wrong_mode", "alias", "duplicate_writer", "extra_notify", "swapped_handles", "missing"])
async def test_ambiguous_live_roles_fail_before_subscribing_or_writing(problem):
    ctrl, _, client, writer, notifier = _runtime(app.B800)
    chars = next(iter(client.services)).characteristics
    if problem == "wrong_mode":
        writer.properties = ["write-without-response"]
    elif problem == "alias":
        notifier.uuid = writer.uuid
    elif problem == "duplicate_writer":
        notifier.properties.append("write")
    elif problem == "extra_notify":
        writer.properties.append("notify")
    elif problem == "swapped_handles":
        writer.handle, notifier.handle = notifier.handle, writer.handle
        client.services.characteristics.update({writer.handle: writer, notifier.handle: notifier})
    else:
        chars.remove(notifier)
    with pytest.raises(BedNotConnectedError) as exc:
        await ctrl.start_notify()
    assert exc.value.translation_key == "zinus_gatt"
    with pytest.raises(BedNotConnectedError):
        await ctrl.preset_flat()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("variant", "control", "cancelled", "expected_moves", "expected_stops"),
    [
        (app.M666, "combined_up", False, 3, 5),
        (app.M666, "back_down", True, 1, 5),
        (app.B800, "back_down", False, 1, 2),
        (app.B800, "legs_down", True, 1, 1),
        (app.B800, "head_up", False, 1, 3),
        (app.B800, "feet_down", True, 1, 3),
    ],
)
async def test_motion_sends_only_the_selected_axis_and_its_release(
    variant, control, cancelled, expected_moves, expected_stops
):
    ctrl, coordinator, client, writer, notifier = _runtime(variant)
    profile = app.PROFILES[variant]
    frame = profile.commands[control]
    timestamps = []

    async def record(_char, data, *, response):
        timestamps.append(round(asyncio.get_running_loop().time() * 1000))
        if cancelled and data == frame:
            coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = record
    with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
        await ctrl.start_notify()
        await ctrl.hold_control(control, 450)
    assert client.start_notify.await_args.args[0] is notifier
    calls = client.write_gatt_char.await_args_list
    assert [call.args for call in calls] == (
        [(writer, frame)] * expected_moves + [(writer, profile.commands["stop"])] * expected_stops
    )
    assert all(call.kwargs == {"response": profile.response} for call in calls)
    if variant == app.M666:
        assert [
            right - left for left, right in zip(timestamps, timestamps[1:], strict=False)
        ] == [150] * (expected_moves - 1) + [100] * expected_stops


@pytest.mark.parametrize("cancelled", [False, True])
async def test_scheduler_distinguishes_button_release_from_cancellation(cancelled):
    ctrl, coordinator, client, _, _ = _runtime(app.B800)
    await ctrl.start_notify()
    scheduler = DeviceCommandScheduler("zinus-test")
    started = asyncio.Event()
    lease = HoldLease("card", 1, "back_up", 1.0)

    async def write(_char, data, *, response):
        if data == zinus_p2.COMMANDS["back_up"]:
            started.set()

    async def hold(context):
        coordinator.cancel_command = context.cancel_event
        await ctrl.hold_control("back_up", 1000)

    client.write_gatt_char.side_effect = write
    await scheduler.enqueue(CommandIntent(hold, kind=CommandKind.HOLD, lease=lease))
    await started.wait()
    await scheduler.async_release_hold(
        lease.owner, lease.generation, on_release=None if cancelled else ctrl.on_gesture_release
    )
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        zinus_p2.COMMANDS["back_up"], *([zinus_p2.COMMANDS["stop"]] * (1 if cancelled else 2))
    ]


async def test_release_and_old_notification_cannot_move_to_a_replacement_link():
    ctrl, coordinator, client, _, notifier = _runtime(app.B800)
    await ctrl.start_notify()
    callback = client.start_notify.await_args.args[1]
    next_client, _, _ = _client(app.B800)

    async def replace_link(_char, _frame, *, response):
        ctrl.on_disconnect()
        coordinator.client = next_client
        coordinator.connection_generation += 1
        coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = replace_link
    with pytest.raises(BedNotConnectedError):
        await ctrl.move_back_up()
    assert client.write_gatt_char.await_count == 1
    coordinator.handle_controller_state_updates.reset_mock()
    callback(notifier, bytearray(b"\x05\x00"))
    coordinator.handle_controller_state_updates.assert_not_called()
    next_client.write_gatt_char.assert_not_awaited()


async def test_m666_shared_level_advances_when_only_one_zone_is_active():
    ctrl, _, client, _, notifier = _runtime(app.M666)
    with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
        await ctrl.start_notify()
        callback = client.start_notify.await_args.args[1]
        callback(notifier, bytearray(b"one\r\ntwo\r"))
        assert ctrl.protocol_diagnostics["text_reply_length"] is None
        callback(notifier, bytearray(b"\n"))
        assert ctrl.protocol_diagnostics["text_reply_length"] == 10
        with pytest.raises(ServiceValidationError) as exc:
            await ctrl.cycle_levels()
        assert exc.value.translation_key == "zinus_massage_timer_required"
        await ctrl.cycle_timer("HEAD")
        await ctrl.cycle_levels()
        await ctrl.cycle_timer("FOOT")
        await ctrl.cycle_levels()
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        *([b"AT+MASS=BOTH HEAD DT20\r\n"] * 3), b"AT+MASS=BOTH HEAD LV10\r\n",
        *([b"AT+MASS=BOTH FOOT DT20\r\n"] * 3),
        b"AT+MASS=BOTH HEAD LV20\r\n", b"AT+MASS=BOTH FOOT LV20\r\n",
    ]


async def test_memory_save_requires_confirmation_and_m666_refuses_oversize_write():
    ctrl, _, client, writer, _ = _runtime(app.M666)
    await ctrl.start_notify()
    with pytest.raises(ServiceValidationError) as exc:
        await ctrl.program_memory(1)
    assert exc.value.translation_key == "button_confirmation_required"
    writer.max_write_without_response_size = 20
    with pytest.raises(BedNotConnectedError) as exc:
        await ctrl.move_back_up()
    assert exc.value.translation_key == "zinus_write_size"
    client.write_gatt_char.assert_not_awaited()

    writer.max_write_without_response_size = 100
    await ctrl.program_memory_confirmed(1)
    client.write_gatt_char.assert_awaited_once_with(
        writer, b"AT+SETMODE=BOTH M1\r\n", response=False
    )


async def test_b800_timer_state_uses_only_the_bound_notification_channel():
    ctrl, coordinator, client, writer, notifier = _runtime(app.B800)
    await ctrl.start_notify()
    callback = client.start_notify.await_args.args[1]
    callback(writer, bytearray(b"\x05\x01"))
    callback(notifier, bytearray(b"\x05\x01\x00"))
    coordinator.handle_controller_state_updates.assert_not_called()
    callback(notifier, bytearray(b"\x05\x01"))
    timer = ctrl.controller_state_sensor_specs[0].state_key
    coordinator.handle_controller_state_updates.assert_called_once_with(timer("20"))

    await ctrl.stop_notify()
    client.stop_notify.assert_awaited_once_with(notifier)
    assert coordinator.handle_controller_state_updates.call_args.args == (timer(None),)


@pytest.mark.parametrize("picker", ["select_app", "select_family"])
@pytest.mark.parametrize("variant", [app.M666, app.B800])
async def test_public_pickers_require_explicit_model_and_receiver(hass, picker, variant):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.flow_id = hass, "zinus-flow"
    flow._app_after_device, flow._typed_address = "device", ADDRESS
    step = getattr(flow, f"async_step_{picker}")
    form = await step()
    assert form["type"] is FlowResultType.FORM
    assert form["data_schema"]({CONF_BED_TYPE: "Zinus智能 app"})[CONF_BED_TYPE] == BED_TYPE_ZINUS

    form = await step({CONF_BED_TYPE: "Zinus智能 app"})
    assert form["step_id"] == "profile_questions"
    schema = form["data_schema"]
    with pytest.raises(vol.MultipleInvalid):
        schema({CONF_ZINUS_RECEIVER: ADDRESS})
    for model in app.MODELS:
        assert schema({CONF_PROTOCOL_VARIANT: model, CONF_ZINUS_RECEIVER: ADDRESS})[
            CONF_PROTOCOL_VARIANT
        ] == model
    form = await flow.async_step_profile_questions({
        CONF_PROTOCOL_VARIANT: variant, CONF_ZINUS_RECEIVER: ADDRESS,
    })
    assert form["step_id"] == "finish_settings"
    assert flow._manual_data[CONF_PROTOCOL_VARIANT] == variant
    assert flow._manual_data[CONF_MOTOR_COUNT] == (4 if variant == app.B800 else 2)


@pytest.mark.parametrize("phase", ["setup", "runtime"])
@pytest.mark.parametrize("rerouted", [False, True])
async def test_fresh_proxy_table_and_same_source_gate(
    hass, monkeypatch, mock_establish_connection, mock_async_ble_device_from_address,
    phase, rerouted,
):
    from homeassistant.components import bluetooth

    cached, _, _ = _client(app.B800)
    refreshed, _, _ = _client(app.B800)
    next(iter(cached.services)).characteristics.clear()
    source = "AA:00:00:BB:CC:DD"
    for client, path_source in ((cached, source), (refreshed, OTHER if rerouted else source)):
        client._connected_scanner = SimpleNamespace(source=path_source)
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client.clear_cache = AsyncMock(return_value=True)
        client.disconnect = AsyncMock(side_effect=lambda receiver=client: setattr(receiver, "is_connected", False))
    device = mock_async_ble_device_from_address.return_value
    device.address, device.name, device.details = ADDRESS, "Zinus 800", {"source": source}
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH, source=source, rssi=-45)
    mock_establish_connection.side_effect = [cached, refreshed]
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_args, **_kwargs: None)
    if phase == "setup":
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass, flow._pending_entry = hass, _data(app.B800)
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_args, **_kw: (evidence, device))
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(
            ADDRESS, "auto", BED_TYPE_ZINUS, app.B800, migration_check=flow._migration_probe_check(),
        )
        assert report.connected is not rerouted, report.error
        refreshed.start_notify.assert_not_awaited()
    else:
        entry = MockConfigEntry(domain=DOMAIN, data={**_data(app.B800), CONF_NAME: "Zinus 800"})
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        monkeypatch.setattr(
            "custom_components.adjustable_bed.coordinator_connection.async_gate_connection",
            lambda *_args, **_kw: (evidence, device),
        )
        try:
            assert await coordinator.async_connect() is not rerouted
            if rerouted:
                refreshed.start_notify.assert_not_awaited()
            else:
                refreshed.start_notify.assert_awaited_once()
        finally:
            await coordinator.async_shutdown()
    cached.clear_cache.assert_awaited_once()
    cached.start_notify.assert_not_awaited()
    for client in (cached, refreshed):
        client.write_gatt_char.assert_not_awaited()
    assert len(mock_establish_connection.await_args_list) == 2
    assert all(call.kwargs["use_services_cache"] is False for call in mock_establish_connection.await_args_list)


@pytest.mark.parametrize(
    ("variant", "ending", "stops"),
    [
        (app.M666, "expiry", 5),
        (app.B800, "expiry", 1),
        (app.B800, "cancelled", 1),
        (app.B800, "released", 2),
    ],
)
async def test_public_timed_move_ends_with_the_matching_release(hass, monkeypatch, variant, ending, stops):
    entry = MockConfigEntry(domain=DOMAIN, data={**_data(variant), CONF_NAME: "Zinus"})
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client, _, _ = _client(variant)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    coordinator._client = client
    ctrl = await create_controller(coordinator, BED_TYPE_ZINUS, variant, None)
    coordinator._controller, coordinator._link_ready = ctrl, True
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_args, **_kwargs: ([(coordinator, "both")], []),
    )
    await async_register_services(hass)
    movement = app.PROFILES[variant].commands["back_up"]
    stop = app.PROFILES[variant].commands["stop"]
    pressed = asyncio.Event()
    timestamps = []

    async def write(_char, payload, *, response):
        timestamps.append(round(asyncio.get_running_loop().time() * 1000))
        if payload == movement:
            pressed.set()

    client.write_gatt_char.side_effect = write
    target = {"device_id": ["bed"], "hold_owner": "card", "hold_generation": 1}
    try:
        with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
            await ctrl.start_notify()
            started_at = round(asyncio.get_running_loop().time() * 1000)
            held = asyncio.create_task(hass.services.async_call(
                DOMAIN, "timed_move", {
                    **target, "motor": "back", "direction": "up", "duration_ms": 200,
                }, blocking=True,
            ))
            if ending != "expiry":
                ready = asyncio.create_task(pressed.wait())
                done, _ = await asyncio.wait((held, ready), return_when=asyncio.FIRST_COMPLETED)
                if held in done:
                    ready.cancel()
                    await held
                    pytest.fail("The lease finished before movement started")
                await hass.services.async_call(
                    DOMAIN, "stop_all", {**target, "hold_cancelled": ending == "cancelled"},
                    blocking=True,
                )
            await held
        assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
            movement, *([stop] * stops)
        ]
        if ending == "expiry":
            assert coordinator.command_scheduler.recent_records[-1].outcome is CommandOutcome.EXPIRED
            offsets = [timestamp - started_at for timestamp in timestamps]
            assert offsets == ([150, 300, 400, 500, 600, 700] if variant == app.M666 else [0, 200])
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("variant", "slots"), [(app.M666, 1), (app.B800, 2)])
async def test_memory_recall_buttons_and_action_follow_the_receiver_commands(
    hass, monkeypatch, variant, slots
):
    entry = MockConfigEntry(domain=DOMAIN, data={**_data(variant), CONF_NAME: "Zinus"})
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client, writer, _ = _client(variant)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE_ZINUS, variant, None)
    coordinator._controller, coordinator._link_ready = controller, True
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_args, **_kwargs: ([(coordinator, "both")], []),
    )
    await async_register_services(hass)
    buttons = {button.unique_id: button for button in _button_entities_for(hass, coordinator)}
    recall_ids = {
        coordinator.entity_unique_id(f"preset_memory_{slot}") for slot in range(1, slots + 1)
    }

    try:
        assert recall_ids <= buttons.keys()
        assert coordinator.entity_unique_id(f"preset_memory_{slots + 1}") not in buttons
        for slot in range(1, slots + 1):
            save = buttons[coordinator.entity_unique_id(f"program_memory_{slot}")]
            assert isinstance(save, ControllerActionButton)
            assert save.extra_state_attributes["requires_confirmation"] is True

        recall = buttons[coordinator.entity_unique_id("preset_memory_1")]
        recall.hass = hass
        with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
            await controller.start_notify()
            await recall.async_press()
            await hass.services.async_call(
                DOMAIN, "goto_preset", {"device_id": ["bed"], "preset": slots}, blocking=True,
            )
        profile = app.PROFILES[variant]
        assert [record.args for record in client.write_gatt_char.await_args_list] == [
            (writer, profile.commands["memory_1"]),
            (writer, profile.commands[f"memory_{slots}"]),
        ]
        assert all(
            record.kwargs["response"] is profile.response
            for record in client.write_gatt_char.await_args_list
        )
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("variant", [app.M666, app.B800])
async def test_lighting_entities_follow_the_receiver_commands(hass, monkeypatch, variant):
    entry = MockConfigEntry(domain=DOMAIN, data={**_data(variant), CONF_NAME: "Zinus"})
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client, _, _ = _client(variant)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE_ZINUS, variant, None)
    coordinator._controller, coordinator._link_ready = controller, True
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    light, = _light_entities_for(hass, coordinator)
    light.hass = hass
    monkeypatch.setattr(light, "async_write_ha_state", Mock())
    buttons = {button.unique_id: button for button in _button_entities_for(hass, coordinator)}
    toggle = buttons.get(coordinator.entity_unique_id("toggle_light"))

    try:
        assert light.assumed_state
        with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
            await controller.start_notify()
            if variant == app.M666:
                assert isinstance(light, AdjustableBedOnOffLight)
                assert light.entity_registry_enabled_default
                assert light.is_on is None
                assert toggle is None
                await light.async_turn_on()
                assert light.is_on is True
                await light.async_turn_off()
                assert light.is_on is False
                expected = [b"AT+ENABLE=LIGHT\r\n"] * 2 + [b"AT+DISABLE=LIGHT\r\n"] * 2
            else:
                assert isinstance(light, AdjustableBedAssumedLight)
                assert not light.entity_registry_enabled_default
                assert toggle is not None
                assert toggle.entity_registry_enabled_default
                toggle.hass = hass
                await toggle.async_press()
                await light.async_toggle()
                expected = [bytes.fromhex("01 00 04 00 00")] * 2
        assert [call.args[1] for call in client.write_gatt_char.await_args_list] == expected
    finally:
        await coordinator.async_shutdown()


async def test_m666_pilates_invalidates_calibrated_position_estimates(hass, monkeypatch):
    entry = MockConfigEntry(domain=DOMAIN, data={**_data(app.M666), CONF_NAME: "Zinus"})
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client, _, _ = _client(app.M666)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE_ZINUS, app.M666, None)
    coordinator._controller, coordinator._link_ready = controller, True
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    manager = await pe.async_setup_position_estimates(hass, entry.entry_id, ((ADDRESS, None),))
    bed = manager.beds[ADDRESS]
    bed.configure({"back": (20.0, 10.0), "legs": (10.0, 8.0)})
    bed.set_reference()
    assert bed.motors["back"].state is pe.EstimateState.TRACKING
    spec = next(spec for spec in controller.controller_button_specs if spec.key == "zinus_pilates")
    button = ControllerActionButton(coordinator, spec)
    button.hass = hass

    try:
        with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
            await controller.start_notify()
            await button.async_press()
        assert client.write_gatt_char.await_args.args[1] == b"AT+MODE=BOTH PILATES\r\n"
        assert bed.motors["back"].reason is pe.EstimateReason.HARDWARE_PRESET
        assert bed.motors["legs"].state is pe.EstimateState.UNKNOWN
    finally:
        await pe.async_unload_position_estimates(hass, entry.entry_id)
        await coordinator.async_shutdown()


async def test_m666_cycle_state_survives_reconnect_and_uncertain_delivery_recovers_at_off(hass):
    _, coordinator, client, _, _ = _runtime(app.M666)
    coordinator.hass = hass
    coordinator.entry = SimpleNamespace(data=_data(app.M666), options={})
    with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
        first = await create_controller(coordinator, BED_TYPE_ZINUS, app.M666, None)
        await first.start_notify()
        await first.cycle_timer("HEAD")
        await first.cycle_levels()
        first.on_disconnect()
        # The app retains its selectors and proves no elapsed-time reset.
        await asyncio.sleep(3600)

        refreshed, _, _ = _client(app.M666)
        coordinator.client = refreshed
        coordinator.connection_generation += 1
        second = await create_controller(coordinator, BED_TYPE_ZINUS, app.M666, None)
        await second.start_notify()
        await second.cycle_levels()
        await second.cycle_timer("HEAD")
        assert [call.args[1] for call in refreshed.write_gatt_char.await_args_list] == [
            b"AT+MASS=BOTH HEAD LV20\r\n", *([b"AT+MASS=BOTH HEAD DT33\r\n"] * 3),
        ]
        refreshed.write_gatt_char.side_effect = BleakError("completion unknown")
        with pytest.raises(BleakError):
            await second.cycle_timer("HEAD")
        refreshed.write_gatt_char.side_effect = None
        with pytest.raises(ServiceValidationError):
            await second.cycle_levels()
        await second.cycle_timer("HEAD")
        assert refreshed.write_gatt_char.await_args.args[1] == b"AT+MASS=BOTH HEAD DT00\r\n"

        coordinator.cancel_command.set()
        await second.cycle_timer("HEAD")
        coordinator.cancel_command.clear()
        await second.cycle_timer("HEAD")
        assert refreshed.write_gatt_char.await_args.args[1] == b"AT+MASS=BOTH HEAD DT20\r\n"


async def test_partial_m666_timer_burst_makes_the_next_setting_explicitly_off():
    ctrl, coordinator, client, _, _ = _runtime(app.M666)
    scheduler = DeviceCommandScheduler("zinus-massage")
    with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
        await ctrl.start_notify()

        async def cycle(context):
            coordinator.cancel_command = context.cancel_event
            await ctrl.cycle_timer("HEAD")

        def cancel_remaining(_char, _frame, *, response):
            coordinator.cancel_command.set()

        client.write_gatt_char.side_effect = cancel_remaining
        await scheduler.execute(CommandIntent(cycle))
        client.write_gatt_char.assert_awaited_once()
        assert client.write_gatt_char.await_args.args[1] == b"AT+MASS=BOTH HEAD DT20\r\n"

        client.write_gatt_char.side_effect = None
        await scheduler.execute(CommandIntent(cycle))
        assert client.write_gatt_char.await_args.args[1] == b"AT+MASS=BOTH HEAD DT00\r\n"
