"""Axis Adjustable Base 1.0.0 (2) actions, state and checked live routes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

import custom_components.adjustable_bed as integration
from custom_components.adjustable_bed import config_flow, const, sensor
from custom_components.adjustable_bed.beds.builder import BuildContext
from custom_components.adjustable_bed.beds.keeson.axis import AxisController, build_controller
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import axis as app
from custom_components.adjustable_bed.profiles.sleep_assist_pro import route_for_id
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import finish_new_bed, form_fields, options_of
from tests.hold_lease_wire import leased_hold, virtual_clock

FIXTURE = json.loads((Path(__file__).parent / "fixtures/axis_vectors.json").read_text())
MODELS = {"A": "mancini", "B": "rio_5", "C": "rio_6"}
ADDRESS = "AA:BB:CC:DD:EE:FF"
AXIS_ID = "KSBT0BCD12345678"
MOTORS = {"head": "back", "foot": "legs", "lumbar": "lumbar"}


def connected(
    model: str,
    *,
    transport=app.REGULAR,
    writer=("write",),
    receiver=("notify",),
    listed_transport=None,
):
    listed = listed_transport or transport
    services = FakeServices(
        {
            "services": {listed.service_uuid: [listed.write_uuid, listed.notify_uuid]},
            "properties": {listed.write_uuid: list(writer), listed.notify_uuid: list(receiver)},
        }
    )
    client = SimpleNamespace(
        address=ADDRESS,
        name=AXIS_ID,
        services=services,
        is_connected=True,
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )
    state = ControllerState()
    coordinator = SimpleNamespace(
        client=client,
        cancel_command=asyncio.Event(),
        motor_pulse_count=2,
        address=ADDRESS,
        controller_state=state,
        position_started_at=None,
        position_sides={},
        record_command_trace=Mock(),
        handle_controller_state_updates=lambda *updates: state.update(
            (update.key, update.value) for update in updates
        ),
    )
    return (
        AxisController(cast("AdjustableBedCoordinator", coordinator), app.MODELS[model], transport),
        coordinator,
        client,
        state,
    )


@pytest.mark.parametrize("row", FIXTURE["writes"], ids=lambda row: row["id"])
async def test_frozen_outbound_through_controller(row):
    variant, _ = row["id"].split("-", 1)
    controller, _, client, _ = connected(MODELS[variant])
    await controller.async_discover_capabilities()
    expected = bytes.fromhex(row["frame"])
    action = row["action"]
    with virtual_clock():
        if action == "Set receiver bed-type flag":
            await controller.async_refresh_diagnostics()
        elif action == "Query receiver status":
            await controller.async_refresh_diagnostics()
            client.write_gatt_char.await_args_list.pop(0)
        elif action in {"Flat", "Zero gravity"}:
            await (controller.preset_flat() if action == "Flat" else controller.preset_zero_g())
        elif action.startswith("Memory"):
            slot = {"I": 1, "II": 2, "III": 3}[action.split()[1]]
            await controller.preset_memory(slot)
        elif action.startswith("Underbed"):
            await controller.lights_toggle()
        elif (
            action.endswith((" up", " down"))
            and action.split()[0].lower() in MOTORS
            and "massage" not in action
        ):
            motor, direction = action.lower().split()
            await controller.hold_control(f"{MOTORS[motor]}_{direction}", 1)
        else:
            keys = {"Clock (upper control)": "massage_timer", "Snore (lower control)": "snore"}
            spec = next(
                item
                for item in controller.controller_button_specs
                if item.key == f"axis_{keys.get(action, action.lower().replace(' ', '_'))}"
            )
            await spec.press_fn(controller)

    frames = [call.args[1] for call in client.write_gatt_char.await_args_list]
    if action == "Set receiver bed-type flag":
        assert frames[0] == expected
    elif action == "Query receiver status":
        assert frames == [expected] * controller.profile.poll_count
    else:
        assert frames == [expected]


@pytest.mark.parametrize("row", FIXTURE["notifications"], ids=lambda row: row["id"])
async def test_frozen_notifications_reach_state_or_diagnostics(row):
    controller, _, client, state = connected(MODELS[row["variant"]])
    await controller.async_discover_capabilities()
    raw = Mock()
    controller.set_raw_notify_callback(raw)
    await controller.start_notify()
    characteristic, callback = client.start_notify.await_args.args
    data = bytes.fromhex(row["input_hex"])
    callback(characteristic, bytearray(data))
    raw.assert_called_once_with(app.REGULAR.notify_uuid, data)
    expected = row["expected"]
    assert state.get(MASSAGE_TIMER_MINUTES) == expected.get("timer_indicator_minutes")
    assert state.get(UNDER_BED_LIGHTS_ON) == expected.get("light_icon_update")
    assert controller.protocol_diagnostics["massage_timer_seconds"] == expected.get("timer_seconds")
    if "raw_hex" in expected:
        assert raw.call_args.args[1].hex(" ") == expected["raw_hex"]


@pytest.mark.parametrize("row", FIXTURE["notifications"][:2], ids=lambda row: row["id"])
async def test_massage_timer_sensor_uses_receiver_feedback(hass, row):
    controller, coordinator, client, state = connected(MODELS[row["variant"]])
    coordinator.motor_count = 2
    coordinator.get_max_angle = lambda _axis: 68.0
    runtime = Mock(
        entry=SimpleNamespace(data={const.CONF_BED_TYPE: const.BED_TYPE_AXIS}),
        capability_controller=controller,
        controller=controller,
        controller_state=state,
        disable_angle_sensing=True,
        device_info=None,
        entity_side=None,
        entity_unique_id=str,
    )
    (timer,) = sensor._sensor_entities_for(hass, runtime)
    assert isinstance(timer, sensor.AdjustableBedControllerStateSensor)
    assert timer.translation_key == "massage_timer"
    assert timer.entity_registry_enabled_default
    assert timer.native_unit_of_measurement == "min"
    assert timer.native_value is None

    await controller.async_discover_capabilities()
    await controller.start_notify()
    characteristic, callback = client.start_notify.await_args.args
    callback(characteristic, bytearray.fromhex(row["input_hex"]))
    assert timer.native_value == row["expected"]["timer_indicator_minutes"]

    controller.on_disconnect()
    assert timer.native_value is None


async def test_light_on_after_reconnect_uses_current_feedback():
    controller, coordinator, old_client, state = connected("mancini")
    await controller.async_discover_capabilities()
    await controller.start_notify()
    old_characteristic, old_callback = old_client.start_notify.await_args.args
    old_report, current_report = (
        bytearray.fromhex(row["input_hex"]) for row in FIXTURE["notifications"][:2]
    )
    old_callback(old_characteristic, old_report)
    assert state.get(UNDER_BED_LIGHTS_ON) is True
    assert state.get(MASSAGE_TIMER_MINUTES) == 10

    old_client.is_connected = False
    controller.on_disconnect()
    assert state.get(UNDER_BED_LIGHTS_ON) is None
    assert state.get(MASSAGE_TIMER_MINUTES) is None
    _, _, current_client, _ = connected("mancini")
    coordinator.client = current_client
    await controller.async_discover_capabilities()
    await controller.start_notify()
    characteristic, callback = current_client.start_notify.await_args.args
    old_callback(old_characteristic, old_report)
    assert state.get(UNDER_BED_LIGHTS_ON) is None

    async def report_on_query(_characteristic, frame, *, response):
        if frame == b"\x00\xb0":
            callback(characteristic, current_report)

    current_client.write_gatt_char.side_effect = report_on_query
    with virtual_clock():
        await controller.lights_on()

    assert state.get(MASSAGE_TIMER_MINUTES) == 20
    assert state.get(UNDER_BED_LIGHTS_ON) is True
    assert current_client.write_gatt_char.await_args.args[1] == bytes.fromhex("04 02 00 02 00 00")


@pytest.mark.parametrize(
    ("model", "delay", "interval", "poll_delay", "poll_count"),
    [("mancini", 0.01, 0.03, 0.2, 1), ("rio_5", 0.1, 0.2, 0.3, 3), ("rio_6", 0.01, 0.03, 0.2, 3)],
)
async def test_movement_cancellation_and_poll_train(model, delay, interval, poll_delay, poll_count):
    controller, coordinator, client, _ = connected(model)
    await controller.async_discover_capabilities()
    with virtual_clock() as clock:
        started = clock.time()
        writes = []

        async def record(_characteristic, frame, *, response):
            writes.append((clock.time() - started, frame))
            if len(writes) == 2:
                coordinator.cancel_command.set()

        client.write_gatt_char.side_effect = record
        with pytest.raises(asyncio.CancelledError):
            await controller.hold_control("back_up", 2000)
        await controller.stop_all()
        assert [at for at, _ in writes] == pytest.approx([delay, delay + interval])
        assert all(frame[:2] == b"\x04\x02" for _, frame in writes)

        coordinator.cancel_command = asyncio.Event()
        writes.clear()
        started = clock.time()
        client.write_gatt_char.side_effect = lambda _c, frame, **_kw: writes.append(
            (clock.time() - started, frame)
        )
        await controller.async_refresh_diagnostics()
        assert [at for at, _ in writes] == pytest.approx(
            [poll_delay, *(poll_delay * (i + 1) for i in range(poll_count))]
        )
        assert writes[0][1].startswith(bytes.fromhex("030610b7"))
        assert [frame for _, frame in writes[1:]] == [bytes.fromhex("00b0")] * poll_count
        writes.clear()
        await controller.async_refresh_diagnostics()
        assert [frame for _, frame in writes] == [bytes.fromhex("00b0")] * poll_count


@pytest.mark.parametrize(
    ("transport", "properties", "response"),
    [
        (app.REGULAR, ("write",), True),
        (app.ALTERNATE, ("write-without-response",), False),
        (app.ALTERNATE, ("write", "write-without-response"), False),
    ],
)
async def test_exact_gatt_roles_and_write_mode(transport, properties, response):
    controller, _, client, _ = connected("mancini", transport=transport, writer=properties)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    assert client.start_notify.await_args.args[0].uuid == transport.notify_uuid
    await controller.preset_flat()
    sent = client.write_gatt_char.await_args
    assert sent.args[0] is client.services.get_characteristic(transport.write_uuid)
    assert sent.kwargs["response"] is response


@pytest.mark.parametrize(
    "failure", ["wrong service", "wrong notify property", "wrong write property"]
)
async def test_gatt_rejects_unqualified_session(failure):
    controller, _, client, _ = connected(
        "mancini",
        listed_transport=app.ALTERNATE if failure == "wrong service" else None,
        writer=("read",) if failure == "wrong write property" else ("write",),
        receiver=("indicate",) if failure == "wrong notify property" else ("notify",),
    )
    with pytest.raises(BedNotConnectedError) as error:
        await controller.async_discover_capabilities()
    assert error.value.translation_key == "axis_gatt_roles"
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    client.write_gatt_char.assert_not_awaited()


async def test_subscription_failure_does_not_gate_writes_and_stale_callbacks_drop():
    controller, _, client, state = connected("mancini")
    await controller.async_discover_capabilities()
    client.start_notify.side_effect = BleakError("subscription failed")
    await controller.start_notify()
    _, stale = client.start_notify.await_args.args
    await controller.preset_flat()
    assert client.write_gatt_char.await_count == 1
    client.start_notify.side_effect = None
    await controller.start_notify()
    char, live = client.start_notify.await_args.args
    stale(char, bytearray(bytes(12) + b"\x01"))
    assert state.get(UNDER_BED_LIGHTS_ON) is None
    live(char, bytearray(bytes(12) + b"\x01"))
    await controller.stop_notify()
    live(char, bytearray(13))
    assert state.get(UNDER_BED_LIGHTS_ON) is True


async def test_models_gate_memory_lumbar_and_optional_features():
    controller, _, client, _ = connected("rio_6")
    await controller.async_discover_capabilities()
    assert controller.memory_slot_count == 3
    assert controller.supports_memory_presets
    assert not controller.supports_memory_programming
    assert not controller.supports_lights
    assert not controller.supports_massage
    assert not controller.controller_button_specs
    assert not controller.controller_state_sensor_specs
    assert {spec.key for spec in controller.motor_control_specs} == {"back", "legs"}
    with pytest.raises(ServiceValidationError):
        await controller.program_memory(1)
    with pytest.raises(ServiceValidationError):
        await controller.lights_toggle()
    with pytest.raises(ServiceValidationError):
        await controller.move_lumbar_up()
    client.write_gatt_char.assert_not_awaited()
    rio_5, _, _, _ = connected("rio_5")
    with pytest.raises(ValueError, match="slot is unavailable"):
        await rio_5.preset_memory(2)


@pytest.mark.parametrize("suffix", ["B", "C", "D"])
def test_shared_discovery_does_not_choose_axis_or_replace_p2(suffix):
    name = f"KSBT0BC{suffix}12345678"
    info = SimpleNamespace(
        name=name,
        address=ADDRESS,
        service_uuids=[app.REGULAR.service_uuid],
        manufacturer_data={},
    )
    assert route_for_id(name) == "p2"
    new = detect_new_bed(info)
    existing = detect_bed_type_detailed(info)
    assert new.confidence < 0.7
    for result in (new, existing):
        assert {const.BED_TYPE_AXIS, const.BED_TYPE_SLEEP_ASSIST_PRO} <= {
            result.bed_type,
            *(result.ambiguous_types or ()),
        }


@pytest.mark.parametrize("name", ["ksbt0bcd12345678", "Ergo_dock", "KSBT001234567890"])
def test_outside_names_supply_no_axis_candidate(name):
    info = SimpleNamespace(name=name, address=ADDRESS, service_uuids=[], manufacturer_data={})
    result = detect_new_bed(info)
    assert const.BED_TYPE_AXIS not in {result.bed_type, *(result.ambiguous_types or ())}


@pytest.mark.parametrize(("prefix", "model"), [
    ("KSBT0BCC", "mancini"), ("KSBT0BCD", "rio_5"), ("KSBT0BCB", "rio_6"),
])
async def test_discovered_axis_prefills_the_model_choice(hass, prefix, model):
    from custom_components.adjustable_bed.setup_questions import setup_profile_for
    from tests.test_detection import _make_service_info

    data = {const.CONF_BED_TYPE: const.BED_TYPE_AXIS}
    profile = setup_profile_for(data)
    assert profile is not None and profile.seed is not None
    discovered = _make_service_info(name=f"{prefix}12345678")
    question = next(q for q in profile.questions if q.key == const.CONF_PRODUCT_TYPE)
    assert question.default_for(profile.seed(hass, data, discovered)) == model
    choices = question.options(data)
    assert choices is not None and prefix in choices[model]
    saved = {**data, const.CONF_PRODUCT_TYPE: "rio_6"}
    assert question.default_for(profile.seed(hass, saved, discovered)) == "rio_6"


async def test_setup_chooses_device_and_model_explicitly(hass):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: app.APP_NAME})
    result = await flow.async_step_manual_entry({"address": ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions(
        {const.CONF_BLE_DEVICE_NAME: "bad_id", const.CONF_PRODUCT_TYPE: "rio_6"}
    )
    assert result["errors"] == {const.CONF_BLE_DEVICE_NAME: "axis_invalid_device_id"}
    flow._finish_with_verify.assert_not_awaited()
    result = await flow.async_step_profile_questions(
        {const.CONF_BLE_DEVICE_NAME: f" {AXIS_ID} ", const.CONF_PRODUCT_TYPE: "rio_6"}
    )
    result = await finish_new_bed(flow, result)
    assert result["type"] == "create_entry"
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[const.CONF_BED_TYPE] == const.BED_TYPE_AXIS
    assert saved["address"] == ADDRESS
    assert saved[const.CONF_BLE_DEVICE_NAME] == AXIS_ID
    assert saved[const.CONF_PRODUCT_TYPE] == "rio_6"  # Manual ID does not rewrite the product.
    assert saved[const.CONF_MOTOR_COUNT] == 2
    assert saved[const.CONF_HAS_LIGHT] is False


async def test_factory_checks_exact_id_and_selects_alternate_on_connected_name(hass):
    _, coordinator, client, _ = connected("mancini")
    coordinator.hass = hass
    coordinator.entry = SimpleNamespace(
        data={
            const.CONF_PRODUCT_TYPE: "mancini",
            const.CONF_BLE_DEVICE_NAME: AXIS_ID,
        }
    )

    def context(name, *, live=True, peer_address=ADDRESS):
        client._connected_device = BLEDevice(peer_address, name, {})
        return BuildContext(
            coordinator=cast("AdjustableBedCoordinator", coordinator),
            bed_type=const.BED_TYPE_AXIS,
            variant=None,
            client=client if live else None,
            device_name=AXIS_ID,
        )

    for name, address in (
        (None, ADDRESS),
        (AXIS_ID[:-1] + "9", ADDRESS),
        ("Ergo_dock42", "AA:BB:CC:DD:EE:01"),
    ):
        with pytest.raises(BedNotConnectedError) as error:
            await build_controller(context(name, peer_address=address))
        assert error.value.translation_key == "axis_device_id_mismatch"
    assert (
        await build_controller(context("Ergo_dock42", live=False))
    ).control_characteristic_uuid == app.REGULAR.write_uuid
    assert (
        await build_controller(context("Ergo_dock42"))
    ).control_characteristic_uuid == app.ALTERNATE.write_uuid


@pytest.mark.parametrize("failure", [None, "notify", "ID", "ambiguous_service"])
async def test_setup_probe_checks_roles_without_issuing_protocol_commands(
    hass, monkeypatch, failure
):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    _, _, client, _ = connected(
        "mancini", receiver=("indicate",) if failure == "notify" else ("notify",)
    )
    client._connected_device = BLEDevice(ADDRESS, AXIS_ID, {})
    if failure == "ambiguous_service":
        client.services.get_service = Mock(side_effect=BleakError("More than one matching service"))
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, client))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "read_ble_device_info", read := AsyncMock())
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    device_id = AXIS_ID[:-1] + "9" if failure == "ID" else AXIS_ID
    result = await flow._probe_capabilities(
        ADDRESS, "auto", const.BED_TYPE_AXIS, axis_device_id=device_id
    )
    assert result.connected is (failure is None), result.error
    assert result.writable_count == int(failure is None)
    assert connect.await_args.kwargs["use_services_cache"] is False
    assert (
        result.axis_receiver_error
        == {
            "notify": "axis_gatt_roles",
            "ambiguous_service": "axis_gatt_roles",
            "ID": "axis_device_id_mismatch",
            None: None,
        }[failure]
    )
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    read.assert_not_awaited()


@pytest.mark.parametrize("end", ["expire", "stop"])
async def test_renewable_hold_outlasts_finite_press_and_sends_no_release(end):
    wire = await leased_hold(
        "axis:rio_6", lambda controller: controller.move_back_up(), end_after_s=0.4, end=end
    )
    assert len(wire.held) > wire.pulse_count
    assert wire.held[0].at_ms == 10
    assert all(write.data == bytes.fromhex("040200000010") for write in wire.held)
    assert wire.after == ()


async def test_expired_finite_hold_cannot_write_through_public_action(
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_establish_connection,
):
    _, _, candidate, _ = connected("mancini")
    mock_bleak_client.services = candidate.services
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            "address": ADDRESS,
            "name": "Axis",
            const.CONF_BED_TYPE: const.BED_TYPE_AXIS,
            const.CONF_PRODUCT_TYPE: "mancini",
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
        unique_id=ADDRESS,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert mock_establish_connection.await_args.kwargs["use_services_cache"] is False
    controller = entry_runtime(hass, entry.entry_id).controller
    assert isinstance(controller, AxisController)
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier((const.DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None

    mock_bleak_client.write_gatt_char.reset_mock()
    action = {"device_id": device.id, "control": "back_up", "duration": 0.1}
    with virtual_clock():
        async with controller.ble_lock:
            move = asyncio.create_task(
                hass.services.async_call(
                    const.DOMAIN,
                    "hold_control",
                    action,
                    blocking=True,
                )
            )
            await asyncio.sleep(0.25)
            assert move.done()
        await move
        moves = [
            call.args[1]
            for call in mock_bleak_client.write_gatt_char.await_args_list
            if call.args[1].startswith(bytes.fromhex("0402"))
        ]
        assert moves == []

        await hass.services.async_call(const.DOMAIN, "hold_control", action, blocking=True)
        moves = [
            call.args[1]
            for call in mock_bleak_client.write_gatt_char.await_args_list
            if call.args[1].startswith(bytes.fromhex("0402"))
        ]
        assert moves == [bytes.fromhex("040200000001")] * 4


@pytest.mark.parametrize("runtime", [False, True])
@pytest.mark.parametrize("route", ["same", "wrong", "missing", "invalid_roles", "wrong_id"])
async def test_axis_proxy_reconnect_uses_the_actual_source_and_fresh_roles(
    hass,
    monkeypatch,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    runtime,
    route,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    _, _, cached, _ = connected("mancini")
    _, _, fresh, _ = connected(
        "mancini",
        transport=app.ALTERNATE,
        receiver=("indicate",) if route == "invalid_roles" else ("notify",),
    )
    for client, source in ((cached, "actual"), (fresh, "other" if route == "wrong" else "actual")):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = int(
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client._connected_scanner = SimpleNamespace(source=source)
        client.clear_cache = AsyncMock(return_value=True)
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)

    if route == "wrong_id":
        cached._connected_device = BLEDevice(ADDRESS, AXIS_ID[:-1] + "9", {"source": "actual"})

    planned = BLEDevice(ADDRESS, AXIS_ID, {"source": "planned"})
    actual = BLEDevice(ADDRESS, "Ergo_dock42", {"source": "actual"})
    sightings = [SimpleNamespace(scanner=SimpleNamespace(source="planned"), ble_device=planned)]
    if route != "missing":
        sightings.append(
            SimpleNamespace(scanner=SimpleNamespace(source="actual"), ble_device=actual)
        )
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address", Mock(return_value=sightings))
    mock_async_ble_device_from_address.return_value = planned
    mock_establish_connection.side_effect = [cached, fresh]
    expected_success = route == "same"
    if runtime:
        monkeypatch.setattr(
            "custom_components.adjustable_bed.coordinator_connection.async_connection_paths",
            lambda *_args: (),
        )
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={
                "address": ADDRESS,
                "name": "Axis",
                const.CONF_BED_TYPE: const.BED_TYPE_AXIS,
                const.CONF_PRODUCT_TYPE: "mancini",
                const.CONF_BLE_DEVICE_NAME: AXIS_ID,
                const.CONF_DISABLE_ANGLE_SENSING: True,
            },
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is expected_success
            if expected_success:
                assert fresh.start_notify.await_args.args[0].uuid == app.ALTERNATE.notify_uuid
        finally:
            await coordinator.async_shutdown()
    else:
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        evidence = AdvertisementEvidence(FreshnessStatus.FRESH, source="planned")
        monkeypatch.setattr(
            config_flow, "async_gate_connection", lambda *a, **kw: (evidence, planned)
        )
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(
            ADDRESS,
            "auto",
            const.BED_TYPE_AXIS,
            axis_device_id=AXIS_ID,
        )
        assert report.connected is expected_success, report.error
        assert report.writable_count == int(expected_success)
        error = {
            "wrong": "fresh_gatt_proxy_cache",
            "missing": "fresh_gatt_proxy_cache",
            "invalid_roles": "axis_gatt_roles",
            "wrong_id": "axis_device_id_mismatch",
        }
        assert report.axis_receiver_error == error.get(route)

    assert all(
        call.kwargs["use_services_cache"] is False
        for call in mock_establish_connection.await_args_list
    )
    assert cached.clear_cache.await_count == int(route != "wrong_id")
    cached.disconnect.assert_awaited_once()
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    fresh.clear_cache.assert_not_awaited()
    if route in ("missing", "wrong_id"):
        mock_establish_connection.assert_awaited_once()
    else:
        assert mock_establish_connection.await_count == 2
        refresh = mock_establish_connection.await_args
        assert refresh.args[1] is actual
        assert refresh.kwargs.get("ble_device_callback") is None
    if not (runtime and expected_success):
        fresh.start_notify.assert_not_awaited()
        fresh.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("recover", ["retry", "reselect"])
async def test_live_rejection_survives_verify_submission_and_inconclusive_retry(
    hass,
    monkeypatch,
    recover,
):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._pending_entry = {
        "address": ADDRESS,
        "name": "Axis",
        const.CONF_BED_TYPE: const.BED_TYPE_AXIS,
        const.CONF_PRODUCT_TYPE: "mancini",
        const.CONF_BLE_DEVICE_NAME: AXIS_ID,
    }
    _, _, wrong, _ = connected("mancini", receiver=("indicate",))
    _, _, right, _ = connected("mancini")
    device = BLEDevice(ADDRESS, AXIS_ID, {})
    for client in (wrong, right):
        client._connected_device = device
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
    seen = AdvertisementEvidence(FreshnessStatus.FRESH), device
    unseen = AdvertisementEvidence(FreshnessStatus.MISSING), None
    monkeypatch.setattr(
        config_flow,
        "async_wait_for_advertisement",
        AsyncMock(side_effect=[seen, unseen, seen]),
    )
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(side_effect=[wrong, right])
    )
    create = AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)

    async def finish_check(progress):
        assert progress["type"] == FlowResultType.SHOW_PROGRESS
        await progress["progress_task"]
        done = await flow.async_step_setup_progress()
        assert done["type"] == FlowResultType.SHOW_PROGRESS_DONE
        assert done["step_id"] == "verify_connection"
        return flow.operation.result

    result = await finish_check(await flow.async_step_setup_progress())
    assert result is not None and not result.succeeded
    assert result.payload.axis_receiver_error == "axis_gatt_roles"
    form = await flow.async_step_verify_connection()
    assert set(options_of(form_fields(form["data_schema"])["action"])) == {
        "retry",
        "change_receiver",
        "change_app",
    }
    for answer in ({}, {"action": "finish"}):
        assert (await flow.async_step_verify_connection(answer))["type"] == FlowResultType.FORM
        create.assert_not_awaited()

    result = await finish_check(await flow.async_step_verify_connection({"action": "retry"}))
    assert result is not None and result.payload.freshness is FreshnessStatus.MISSING
    await flow.async_step_verify_connection()
    assert (await flow.async_step_verify_connection({"action": "finish"}))[
        "type"
    ] == FlowResultType.FORM
    create.assert_not_awaited()
    if recover == "reselect":
        result = await flow.async_step_verify_connection({"action": "change_receiver"})
        assert result["step_id"] == "manual_entry"
        create.assert_not_awaited()
        return

    result = await finish_check(await flow.async_step_verify_connection({"action": "retry"}))
    assert result is not None and result.succeeded
    assert (await flow.async_step_verify_connection())["type"] == FlowResultType.FORM
    assert (await flow.async_step_verify_connection({}))["type"] == FlowResultType.CREATE_ENTRY
    create.assert_awaited_once()


async def _start_registered_axis_setup(hass, device_id):
    flows = hass.config_entries.flow
    result = await flows.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    flow_id = result["flow_id"]
    await flows.async_configure(flow_id, {"address": "select_by_app"})
    await flows.async_configure(flow_id, {const.CONF_BED_TYPE: app.APP_NAME})
    await flows.async_configure(flow_id, {"address": ADDRESS})
    result = await flows.async_configure(
        flow_id,
        {const.CONF_BLE_DEVICE_NAME: device_id, const.CONF_PRODUCT_TYPE: "mancini"},
    )
    if result["step_id"] == "finish_settings":
        result = await flows.async_configure(flow_id, {"name": "Axis"})
    return result


async def _axis_verify_form(hass, progress):
    assert progress["type"] == FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(progress["flow_id"])
    assert result["step_id"] == "verify_connection"
    return result


async def _open_axis_setup(hass):
    return await _axis_verify_form(hass, await _start_registered_axis_setup(hass, AXIS_ID))


@pytest.mark.parametrize("failure", ["no_scanner", "no_advertisement", "first_connect", "link_dropped"])
async def test_registered_axis_id_requires_a_complete_probe(
    hass, enable_custom_integrations, monkeypatch, failure,
):
    _, _, dropped, _ = connected("mancini")
    _, _, valid, _ = connected("mancini")
    peer = BLEDevice(ADDRESS, AXIS_ID, {"source": "host"})
    dropped._connected_device = peer
    valid._connected_device = peer
    valid.disconnect.side_effect = lambda: setattr(valid, "is_connected", False)
    if failure == "link_dropped":
        client_source = config_flow.client_source

        def drop_during_path_lookup(client):
            if client is dropped:
                dropped.is_connected = False
            return client_source(client)

        monkeypatch.setattr(config_flow, "client_source", drop_during_path_lookup)
    connect_results = {
        "first_connect": [BleakError("Connection failed")],
        "link_dropped": [dropped],
    }.get(failure, [])
    scanners = Mock(return_value=0 if failure == "no_scanner" else 1)
    monkeypatch.setattr(bluetooth, "async_scanner_count", scanners)
    seen = AdvertisementEvidence(FreshnessStatus.FRESH, source="host"), peer
    missing = AdvertisementEvidence(FreshnessStatus.MISSING), None
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement",
        AsyncMock(side_effect=[seen if connect_results else missing, seen]),
    )
    establish = AsyncMock(side_effect=[*connect_results, valid])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(integration, "async_setup_entry", AsyncMock(return_value=True))

    manager = hass.config_entries.flow
    form = await _open_axis_setup(hass)
    flow_id = form["flow_id"]
    assert set(options_of(form_fields(form["data_schema"])["action"])) == {
        "retry", "change_receiver", "change_app",
    }
    with pytest.raises(InvalidData):
        await manager.async_configure(flow_id, {"action": "finish"})
    assert not hass.config_entries.async_entries(const.DOMAIN)
    assert establish.await_count == len(connect_results)

    scanners.return_value = 1
    await _axis_verify_form(hass, await manager.async_configure(flow_id, {"action": "retry"}))
    created = await manager.async_configure(flow_id, {})
    assert created["type"] == FlowResultType.CREATE_ENTRY
    assert created["data"][const.CONF_BLE_DEVICE_NAME] == AXIS_ID
    assert all(call.kwargs["use_services_cache"] is False for call in establish.await_args_list)


@pytest.mark.parametrize("scanner_available", [False, True])
async def test_registered_axis_without_id_can_finish_when_unreachable(
    hass, enable_custom_integrations, monkeypatch, scanner_available,
):
    monkeypatch.setattr(bluetooth, "async_scanner_count", Mock(return_value=int(scanner_available)))
    advertisement = AsyncMock(return_value=(AdvertisementEvidence(FreshnessStatus.MISSING), None))
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", advertisement)
    establish = AsyncMock()
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(integration, "async_setup_entry", AsyncMock(return_value=True))

    result = await _start_registered_axis_setup(hass, "")
    if scanner_available:
        form = await _axis_verify_form(hass, result)
        result = await hass.config_entries.flow.async_configure(form["flow_id"], {"action": "finish"})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert not result["data"].get(const.CONF_BLE_DEVICE_NAME)
    assert advertisement.await_count == int(scanner_available)
    establish.assert_not_awaited()


@pytest.mark.parametrize("runtime", [False, True])
@pytest.mark.parametrize("source", ["host", "cacheless_proxy"])
@pytest.mark.parametrize("name", ["Ergo_dock42", AXIS_ID[:-1] + "9", None])
async def test_rerouted_axis_uses_the_connected_peer_name(
    hass,
    enable_custom_integrations,
    monkeypatch,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    runtime,
    source,
    name,
):
    from bleak_esphome.backend.client import ESPHomeClient

    alternate = name == "Ergo_dock42"
    _, _, client, _ = connected("mancini", transport=app.ALTERNATE if alternate else app.REGULAR)
    planned = BLEDevice(ADDRESS, AXIS_ID, {"source": "planned"})
    actual = BLEDevice(ADDRESS, name, {"source": "actual"}) if name is not None else None
    client._connected_scanner = SimpleNamespace(source="actual")
    if source == "host":
        client._connected_device = actual
    else:
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = 0
        client._backend._ble_device = actual
    client.clear_cache = AsyncMock(return_value=True)
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    # Only the planned scanner has a cached sighting. It must not supply a
    # name for the live link, even if the actual backend has none.
    sightings = [SimpleNamespace(scanner=SimpleNamespace(source="planned"), ble_device=planned)]
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address", Mock(return_value=sightings))
    mock_async_ble_device_from_address.return_value = planned
    mock_establish_connection.side_effect = [client]

    if runtime:
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={
                "address": ADDRESS,
                "name": "Axis",
                const.CONF_BED_TYPE: const.BED_TYPE_AXIS,
                const.CONF_PRODUCT_TYPE: "mancini",
                const.CONF_BLE_DEVICE_NAME: AXIS_ID,
                const.CONF_DISABLE_ANGLE_SENSING: True,
            },
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        monkeypatch.setattr(coordinator, "_refresh_diagnostic_polling_schedule", lambda: None)
        try:
            assert await coordinator.async_connect() is alternate
            if alternate:
                assert client.start_notify.await_args.args[0].uuid == app.ALTERNATE.notify_uuid
            else:
                client.start_notify.assert_not_awaited()
        finally:
            await coordinator.async_shutdown()
    else:
        monkeypatch.setattr(
            config_flow,
            "async_wait_for_advertisement",
            AsyncMock(
                return_value=(
                    AdvertisementEvidence(FreshnessStatus.FRESH, source="planned"),
                    planned,
                )
            ),
        )
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        monkeypatch.setattr(integration, "async_setup_entry", AsyncMock(return_value=True))
        form = await _open_axis_setup(hass)
        if alternate:
            created = await hass.config_entries.flow.async_configure(form["flow_id"], {})
            assert created["type"] == FlowResultType.CREATE_ENTRY
        else:
            with pytest.raises(InvalidData):
                await hass.config_entries.flow.async_configure(
                    form["flow_id"], {"action": "finish"}
                )
            assert not hass.config_entries.async_entries(const.DOMAIN)
        client.start_notify.assert_not_awaited()

    mock_establish_connection.assert_awaited_once()
    assert mock_establish_connection.await_args.kwargs["use_services_cache"] is False
    client.clear_cache.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("first_name", [None, AXIS_ID[:-1] + "9"])
async def test_registered_axis_setup_preserves_peer_rejection_across_failed_proxy_refresh(
    hass,
    enable_custom_integrations,
    monkeypatch,
    first_name,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    def cached_client(name, receiver=("notify",)):
        _, _, client, _ = connected("mancini", receiver=receiver)
        client._connected_device = BLEDevice(ADDRESS, name, {"source": "proxy"})
        client._connected_scanner = SimpleNamespace(source="proxy")
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = int(
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client.clear_cache = AsyncMock(return_value=True)
        client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
        return client

    first = cached_client(first_name)
    retry = cached_client(None) if first_name is not None else first
    stale = cached_client(AXIS_ID, receiver=("indicate",))
    fresh = cached_client(AXIS_ID)
    failed_reconnect = BleakError("Could not reconnect after clearing the proxy cache")
    results = (
        [first, retry, failed_reconnect] if first_name is not None else [first, failed_reconnect]
    )
    establish = AsyncMock(side_effect=[*results, stale, fresh])
    planned = BLEDevice(ADDRESS, AXIS_ID, {"source": "planned"})
    sightings = [
        SimpleNamespace(scanner=SimpleNamespace(source="proxy"), ble_device=retry._connected_device)
    ]
    scanner_devices = Mock(return_value=sightings)
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address", scanner_devices)
    monkeypatch.setattr(
        config_flow,
        "async_wait_for_advertisement",
        AsyncMock(
            return_value=(
                AdvertisementEvidence(FreshnessStatus.FRESH, source="planned"),
                planned,
            )
        ),
    )
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(integration, "async_setup_entry", AsyncMock(return_value=True))

    flows = hass.config_entries.flow
    form = await _open_axis_setup(hass)
    flow_id = form["flow_id"]
    expected = "fresh_gatt_proxy_cache" if first_name is None else "axis_device_id_mismatch"
    assert form["description_placeholders"]["capabilities"] == str(BedNotConnectedError(expected))
    with pytest.raises(InvalidData):
        await flows.async_configure(flow_id, {"action": "finish"})
    assert not hass.config_entries.async_entries(const.DOMAIN)

    if first_name is not None:
        establish.assert_awaited_once()
        first.clear_cache.assert_not_awaited()

        progress = await flows.async_configure(flow_id, {"action": "retry"})
        assert progress["type"] == FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        form = await flows.async_configure(flow_id)
        assert form["description_placeholders"]["capabilities"] == str(
            BedNotConnectedError(expected)
        )
        with pytest.raises(InvalidData):
            await flows.async_configure(flow_id, {"action": "finish"})
        assert not hass.config_entries.async_entries(const.DOMAIN)

    retry.clear_cache.assert_awaited_once()
    assert establish.await_count == len(results)
    assert establish.await_args.args[1] is retry._connected_device

    scanner_devices.return_value = [
        SimpleNamespace(scanner=stale._connected_scanner, ble_device=stale._connected_device)
    ]
    await _axis_verify_form(hass, await flows.async_configure(flow_id, {"action": "retry"}))
    created = await flows.async_configure(flow_id, {})
    assert created["type"] == FlowResultType.CREATE_ENTRY
    assert created["data"][const.CONF_BLE_DEVICE_NAME] == AXIS_ID
    stale.clear_cache.assert_awaited_once()
    assert establish.await_args.args[1] is stale._connected_device
    assert all(call.kwargs["use_services_cache"] is False for call in establish.await_args_list)
    for client in (first, retry, stale, fresh):
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
