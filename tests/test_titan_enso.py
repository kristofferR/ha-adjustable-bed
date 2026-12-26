"""Frozen Titan by Enso vectors and the live admission/cleanup boundaries."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.app_profiles import per_side_profile
from custom_components.adjustable_bed.beds.keeson.titan_enso import TitanEnsoController
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.command_scheduler import Delivery, delivered
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import (
    BedCommandFailedError,
    BedCommandTimedOutError,
    BedNotConnectedError,
)
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import enso
from custom_components.adjustable_bed.profiles.keeson_qualified import TITAN_RECEIVER
from custom_components.adjustable_bed.setup_questions import setup_profile
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _fresh_gate
from tests.test_dynasty_base_a import ADDRESS, written
from tests.test_enso import bed as enso_bed
from tests.test_soflier import _configure_client

BED_TYPE = const.BED_TYPE_TITAN_ENSO
CONFIRMED_ADDRESS = const.CONF_TITAN_ENSO_CONFIRMED_ADDRESS
OTHER_ADDRESS = "AA:BB:CC:DD:EE:01"
VECTORS = {
    row["id"]: row for row in json.loads(
        (Path(__file__).parent / "fixtures/titan_enso/vectors.json").read_text()
    )
}
RELEASE = bytes.fromhex(VECTORS["write-release"]["expected_bytes"])
BACK_UP = bytes.fromhex(VECTORS["write-back_up"]["expected_bytes"])
HELD_METHODS = {
    "back_up": ("move_back_up", ()),
    "back_down": ("move_back_down", ()),
    "foot_up": ("move_feet_up", ()),
    "foot_down": ("move_feet_down", ()),
    "lumbar_up": ("move_lumbar_up", ()),
    "lumbar_down": ("move_lumbar_down", ()),
    "memory_a": ("preset_memory", (1,)),
    "memory_b": ("preset_memory", (2,)),
    "timer_presets": ("action", ("timer_memory_page",)),
}
SINGLE_METHODS = {
    "zero_gravity": ("preset_zero_g", ()),
    "flat": ("preset_flat", ()),
    "timer_massage": ("action", ("timer_massage_page",)),
    "head_massage_up": ("action", ("head_massage_increase",)),
    "head_massage_down": ("action", ("head_massage_decrease",)),
    "foot_massage_up": ("action", ("foot_massage_increase",)),
    "foot_massage_down": ("action", ("foot_massage_decrease",)),
    "massage_level": ("action", ("massage_level",)),
    "lamp": ("lights_toggle", ()),
}
# Home Assistant keeps both displays live at once. The sealed UI expectations
# represent one Android page at a time.
FEEDBACK = {
    "16_timer_10": (False, 10),
    "16_timer_20": (True, 20),
    "16_timer_hidden": (False, 0),
    "16_lamp_active_graphic": (True, None),
    "16_lamp_inactive_graphic": (False, 10),
    "16_status_inhibited": (None, None),
    "19_timer_30": (False, 30),
    "19_lamp": (True, 0),
    "19_status_inhibited": (None, None),
    "19_unmapped_timer": (False, None),
    "19_unmapped_fragment": (True, 20),
    "reject_17": (None, None),
    "reject_18": (None, None),
    "reject_empty": (None, None),
    "reject_wrong_characteristic": (None, None),
}


def advertise(monkeypatch, *, address=ADDRESS, age=0, rssi=-55, connectable=True):
    info = SimpleNamespace(
        address=address, connectable=connectable, time=advertisement_time_marker() - age,
        rssi=rssi, source="hci0", name=None, manufacturer_data={}, service_uuids=[], service_data={},
    )
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *a, **kw: info)
    return info


async def controller_fixture(monkeypatch, *, wwr=False, subscribe_error=None, backend=None):
    _, coordinator, client, state = await enso_bed("3", response=not wwr)
    advertise(monkeypatch)
    client.address = ADDRESS
    client._backend = backend
    coordinator.address = ADDRESS
    coordinator.position_started_at = None
    coordinator.position_sides = {}
    coordinator.motor_pulse_count = 99  # Stale settings cannot lengthen a Titan tap.
    coordinator.hass = None
    coordinator.connection_generation = 1
    coordinator.entry = SimpleNamespace(data={CONFIRMED_ADDRESS: ADDRESS})
    client.start_notify.side_effect = subscribe_error
    controller = TitanEnsoController(coordinator)
    await controller.async_on_connect(SimpleNamespace(client=client, is_current=lambda: True))
    return controller, coordinator, client, state


@pytest.mark.parametrize("key", (*HELD_METHODS, *SINGLE_METHODS))
async def test_frozen_command_vectors_at_gatt_boundary(monkeypatch, key):
    controller, _, client, _ = await controller_fixture(monkeypatch, wwr=True)
    frame = bytes.fromhex(VECTORS[f"write-{key}"]["expected_bytes"])
    held = key in HELD_METHODS
    method, args = (HELD_METHODS | SINGLE_METHODS)[key]
    writes = []

    async def write(characteristic, data, *, response):
        assert characteristic is client.services[0].characteristics[0]
        assert response is False
        writes.append((clock.now, bytes(data)))

    client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        await getattr(controller, method)(*args)
    if held:
        assert writes == [(0, frame), (0.2, RELEASE)]
    else:
        assert writes == [(0.1, frame)]


@pytest.mark.parametrize("number", (1, 2, 3))
async def test_rename_writes_the_frozen_name_frames(monkeypatch, number):
    controller, coordinator, client, _ = await controller_fixture(monkeypatch)
    row = VECTORS[f"write-name-{number}"]
    assert controller.supports_device_rename
    controller.validate_device_rename(row["inputs"]["name"])
    await controller.rename_device(row["inputs"]["name"])
    assert [bytes(c.args[1]) for c in client.write_gatt_char.await_args_list] == [
        bytes.fromhex(row["expected_bytes"])
    ]
    # The typed name stays out of support bundles.
    assert coordinator.record_command_trace.call_args.kwargs["payload"] == {
        "redacted": True, "length": 18, "command": "rename",
    }
    assert enso.rename(row["inputs"]["name"]) == bytes.fromhex(row["expected_bytes"])


async def test_rename_rejects_an_empty_or_long_name_before_writing(monkeypatch):
    controller, _, client, _ = await controller_fixture(monkeypatch)
    for name in (" \t ", "ABCDEFGHIJKLMNO"):
        with raises_key("enso_name_invalid"):
            controller.validate_device_rename(name)
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("key", FEEDBACK)
async def test_frozen_feedback_through_the_subscribed_handle(monkeypatch, key):
    _, _, client, state = await controller_fixture(monkeypatch)
    char, receive = client.start_notify.await_args.args
    row = VECTORS[f"parse-{key}"]
    sender = SimpleNamespace(handle=char.handle, uuid=row["inputs"]["uuid"])
    raw = row["expected_bytes"]
    receive(sender, bytearray.fromhex("" if raw == "(empty input fixture)" else raw))
    assert (state.get(UNDER_BED_LIGHTS_ON), state.get(MASSAGE_TIMER_MINUTES)) == FEEDBACK[key]
    client.write_gatt_char.assert_not_awaited()


async def test_feedback_is_optional_and_callbacks_expire_with_the_link(monkeypatch):
    controller, coordinator, client, state = await controller_fixture(monkeypatch)
    char, receive = client.start_notify.await_args.args
    data = bytearray.fromhex(VECTORS["parse-16_timer_20"]["expected_bytes"])
    receive(char, data)
    assert state.get(MASSAGE_TIMER_MINUTES) == 20
    invalid_timer = bytearray.fromhex(VECTORS["parse-19_unmapped_timer"]["expected_bytes"])
    receive(char, invalid_timer)
    assert state.get(MASSAGE_TIMER_MINUTES) == 20
    coordinator.connection_generation += 1
    receive(char, data)
    assert state.get(UNDER_BED_LIGHTS_ON) is False
    controller.on_disconnect()
    receive(char, data)
    assert state.get(MASSAGE_TIMER_MINUTES) is None

    controller, _, client, _ = await controller_fixture(monkeypatch, subscribe_error=BleakError())
    with virtual_clock():
        await controller.preset_flat()
    assert written(client) == [bytes.fromhex(VECTORS["write-flat"]["expected_bytes"])]
    assert client.start_notify.await_count == 1


@pytest.mark.parametrize(
    "invalid_packet",
    [{"address": OTHER_ADDRESS}, {"age": 100}, {"age": -1}, {"rssi": -127}, {"connectable": False}],
)
def test_candidate_uses_the_latest_exact_valid_packet(monkeypatch, invalid_packet):
    advertise(monkeypatch)
    TITAN_RECEIVER.require_candidate(None, ADDRESS)
    advertise(monkeypatch, **invalid_packet)
    with raises_key("titan_enso_receiver", BedNotConnectedError):
        TITAN_RECEIVER.require_candidate(None, ADDRESS)


@pytest.mark.parametrize(
    ("role", "peer", "confirmed", "changed", "accepted"),
    [
        ("write", ADDRESS, True, False, True),
        ("write-without-response", ADDRESS, True, False, True),
        ("dual", ADDRESS, True, False, True),
        ("read", ADDRESS, True, False, False),
        ("duplicate-writer", ADDRESS, True, False, False),
        ("missing", ADDRESS, True, False, False),
        ("write", OTHER_ADDRESS, True, False, False),
        ("write", ADDRESS, False, False, False),
        ("write", ADDRESS, True, True, False),
    ],
)
async def test_setup_admits_only_the_confirmed_latest_peer_and_a_unique_writer(
    hass, monkeypatch, mock_bleak_client, role, peer, confirmed, changed, accepted,
):
    info = advertise(monkeypatch)
    _configure_client(mock_bleak_client, role=role, address=peer)
    freshness, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (freshness, device))

    async def establish(*args, **kwargs):
        assert kwargs["use_services_cache"] is False
        if changed:
            info.rssi = -127
        return mock_bleak_client

    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    report = await flow._probe_capabilities(
        ADDRESS, "auto", BED_TYPE, qualified_keeson_confirmed=confirmed,
    )
    assert report.qualified_keeson_receiver_valid is accepted
    assert report.connected is accepted
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()


@pytest.fixture
def titan_entry(
    hass, monkeypatch, mock_coordinator_connected, mock_bleak_client,
    mock_async_ble_device_from_address,
):
    advertise(monkeypatch)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    _configure_client(mock_bleak_client)
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED_TYPE, CONFIRMED_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    return entry


async def test_toggle_button_service_runs_when_feedback_subscription_fails(
    hass, enable_custom_integrations, titan_entry, mock_bleak_client,
):
    from homeassistant.helpers import entity_registry as er

    client = mock_bleak_client
    client.services[1].characteristics[0].properties = ["notify"]
    client.start_notify.side_effect = BleakError("no feedback subscription")
    assert await hass.config_entries.async_setup(titan_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    toggle = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_toggle_light")
    light = registry.async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights")
    assert toggle and light
    toggle_state = hass.states.get(toggle)
    assert toggle_state and toggle_state.attributes["light_toggle_fallback"] is True
    assert toggle_state.attributes["card_role"] == "toggle"
    assert hass.states.get(light).state == "unknown"
    with virtual_clock():
        await hass.services.async_call("button", "press", {"entity_id": toggle}, blocking=True)
    assert client.start_notify.await_count
    assert written(client) == [bytes.fromhex(VECTORS["write-lamp"]["expected_bytes"])]
    assert hass.states.get(light).state == "unknown"


@pytest.mark.parametrize(
    ("control", "vector"),
    [("head_up", "write-back_up"), ("timer_memory_page", "write-timer_presets")],
)
async def test_scoped_service_releases_titan_scheduler_hold(
    hass, enable_custom_integrations, titan_entry, mock_bleak_client, control, vector,
):
    from homeassistant.helpers import device_registry as dr

    assert await hass.config_entries.async_setup(titan_entry.entry_id)
    await hass.async_block_till_done()
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), titan_entry.entry_id)
    (device,) = devices
    target = {
        "device_id": device.id,
        "hold_owner": "titan-card",
        "hold_generation": 1,
    }
    first_write = asyncio.Event()
    writes = []

    async def write(characteristic, data, *, response):
        writes.append((clock.now, bytes(data)))
        first_write.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        held = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN, "hold_control", {**target, "control": control, "duration": 0.75},
                blocking=True,
            )
        )
        await asyncio.wait_for(first_write.wait(), timeout=0.5)
        await asyncio.sleep(0.025)
        released_at = clock.now
        await hass.services.async_call(const.DOMAIN, "stop_all", target, blocking=True)
        await held

    frame = bytes.fromhex(VECTORS[vector]["expected_bytes"])
    assert [payload for _, payload in writes] == [frame, RELEASE]
    assert writes[-1][0] == pytest.approx(released_at + 0.1)


@pytest.mark.parametrize(("stall", "error_type", "release_at"), [
    (False, BedCommandFailedError, 0.25),
    (True, BedCommandTimedOutError, 3.1),
])
async def test_public_tap_reports_late_ack_failure_after_one_original_release(
    hass, titan_entry, mock_bleak_client, stall, error_type, release_at,
):
    coordinator = AdjustableBedCoordinator(hass, titan_entry)
    assert await coordinator.async_connect()
    client = mock_bleak_client
    deliveries: list[Delivery] = []
    writes = []

    async def write(characteristic, data, *, response):
        assert response is True
        writes.append((round(clock.now, 3), characteristic, bytes(data)))
        if bytes(data) == BACK_UP:
            if stall:
                await asyncio.Future()
            await asyncio.sleep(0.15)
            raise BleakError("write failed after the tap expired")

    async def tap(controller):
        with delivered(deliveries.append):
            await controller.move_back_up()

    client.write_gatt_char.side_effect = write
    writer = client.services[0].characteristics[0]
    with virtual_clock() as clock, pytest.raises(error_type):
        await coordinator.async_execute_controller_command(tap)
    coordinator._cancel_disconnect_timer()
    assert deliveries == [Delivery.NONE]
    assert writes == [(0, writer, BACK_UP), (release_at, writer, RELEASE)]


async def test_esphome_requires_unacknowledged_writes_and_never_waits_for_a_late_ack(
    monkeypatch,
):
    from aioesphomeapi import APIClient

    # Protobuf declares the message dynamically.
    from aioesphomeapi.api_pb2 import (
        BluetoothGATTWriteResponse,  # ty: ignore[missing-module-member]
    )
    from bleak_esphome.backend.client import ESPHomeClient

    backend = Mock(spec=ESPHomeClient)
    controller, coordinator, client, _ = await controller_fixture(monkeypatch, wwr=True, backend=backend)
    writer = client.services[0].characteristics[0]
    writer.properties = ["write"]
    with raises_key("titan_enso_proxy_write", BedNotConnectedError):
        await controller.async_on_connect(SimpleNamespace(client=client, is_current=lambda: True))
    client.write_gatt_char.assert_not_awaited()

    writer.properties.append("write-without-response")
    await controller.async_on_connect(SimpleNamespace(client=client, is_current=lambda: True))
    address = int(coordinator.address.replace(":", ""), 16)
    late_ack = BluetoothGATTWriteResponse(address=address, handle=writer.handle)
    proxy = Mock(send_messages_await_response_complex=AsyncMock(return_value=[late_ack]))
    api = APIClient("proxy.test", 6053, None)
    monkeypatch.setattr(APIClient, "_get_connection", lambda _: proxy)

    async def write(characteristic, data, *, response):
        await api.bluetooth_gatt_write(address, characteristic.handle, data, response)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.move_back_up()
    proxy.send_messages_await_response_complex.assert_not_awaited()
    requests = [call.args[0] for call in proxy.send_message.call_args_list]
    assert [(req.address, req.handle, req.response, req.data) for req in requests] == [
        (address, writer.handle, False, BACK_UP),
        (address, writer.handle, False, RELEASE),
    ]


@pytest.mark.parametrize("exit_mode", ("stop", "task", "replaced"))
async def test_hold_settles_the_write_and_releases_only_on_the_original_link(
    hass, titan_entry, mock_bleak_client, exit_mode,
):
    client = mock_bleak_client
    coordinator = AdjustableBedCoordinator(hass, titan_entry)
    assert await coordinator.async_connect()
    submitted, settle = asyncio.Event(), asyncio.Event()
    replacement = Mock(is_connected=True, address=ADDRESS, write_gatt_char=AsyncMock())

    async def write(_, frame, *, response):
        if bytes(frame) == BACK_UP:
            submitted.set()
            await settle.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        movement = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 550))
        )
        await submitted.wait()
        if exit_mode == "task":
            movement.cancel()
            stopped = movement
        else:
            stopped = coordinator.admit_stop_command()
            if exit_mode == "replaced":
                coordinator._client = replacement
        await asyncio.sleep(0)
        assert written(client) == [BACK_UP]
        assert not stopped.done()
        settle.set()
        if exit_mode == "replaced":
            with raises_key("titan_enso_receiver", BedNotConnectedError):
                await stopped
            await asyncio.gather(movement, return_exceptions=True)
        elif exit_mode == "task":
            with pytest.raises(asyncio.CancelledError):
                await movement
        else:
            await stopped
            await movement
    coordinator._cancel_disconnect_timer()
    assert written(client) == ([BACK_UP] if exit_mode == "replaced" else [BACK_UP, RELEASE])
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("held", "stop"), [(True, True), (False, True), (True, False)])
async def test_hold_expiry_or_stop_while_waiting_for_write_lane_writes_nothing(
    monkeypatch, held, stop,
):
    controller, coordinator, client, _ = await controller_fixture(monkeypatch)
    with virtual_clock():
        async with controller._ble_lock:
            running = asyncio.create_task(
                controller.hold_control("head_up", 500 if stop else 100)
                if held else controller.preset_flat()
            )
            await asyncio.sleep(0.15)
            if stop:
                coordinator.cancel_command.set()
            await running
    client.write_gatt_char.assert_not_awaited()


async def test_refresh_delay_starts_when_the_previous_write_returns(monkeypatch):
    controller, _, client, _ = await controller_fixture(monkeypatch)
    writes = []

    async def write(_, data, *, response):
        assert response is True
        writes.append((round(clock.now, 3), bytes(data)))
        if bytes(data) == BACK_UP:
            await asyncio.sleep(0.065)

    client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        await controller.hold_control("head_up", 310)
        await controller.stop_all()
    assert writes == [(0.0, BACK_UP), (0.165, BACK_UP), (0.41, RELEASE)]


async def test_bluez_checks_cancellation_before_retrying_a_rejected_motion(monkeypatch):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
    from dbus_fast import Message, MessageType

    backend = Mock(spec=BleakClientBlueZDBus)
    controller, coordinator, client, _ = await controller_fixture(monkeypatch, backend=backend)
    writer = client.services[0].characteristics[0]
    writer.obj = ("/org/bluez/hci0/service0001/char0002", {})
    submitted, settle = asyncio.Event(), asyncio.Event()
    writes = []

    async def request(message):
        writes.append(message.body[0])
        if len(writes) == 1:
            submitted.set()
            await settle.wait()
            return Message(
                message_type=MessageType.ERROR, reply_serial=1, error_name=BLUEZ_ERROR_IN_PROGRESS,
            )
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    backend._bus = SimpleNamespace(call=request)
    with virtual_clock():
        movement = asyncio.create_task(controller.hold_control("head_up", 500))
        await submitted.wait()
        coordinator.cancel_command.set()
        settle.set()
        await movement
    assert writes == [BACK_UP, RELEASE]
    client.write_gatt_char.assert_not_awaited()


async def test_profile_exposes_only_bedding3_and_keeps_address_side_specific(
    monkeypatch, mock_bluetooth_service_info,
):
    controller, _, client, _ = await controller_fixture(monkeypatch)
    info = mock_bluetooth_service_info
    info.name = info.device.name = "Titan by Enso Avante Garde"
    info.service_uuids = [const.KEESON_BASE_SERVICE_UUID]
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type != BED_TYPE and BED_TYPE not in (detected.ambiguous_types or ())
    profile = setup_profile(BED_TYPE)
    settings = profile.settled({const.CONF_MOTOR_COUNT: 4})
    assert settings[const.CONF_MOTOR_COUNT] == 3
    assert CONFIRMED_ADDRESS in per_side_profile(BED_TYPE, None).keys
    assert resolve_profile_id({const.CONF_BED_TYPE: BED_TYPE}) == BED_TYPE
    assert {spec.key for spec in controller.motor_control_specs} == {"head", "feet", "lumbar"}
    assert controller.memory_slot_count == 2
    assert not controller.supports_memory_programming
    assert controller.supports_device_rename
    assert not controller.supports_single_address_pairing
    assert "massage_mode" not in controller.held_control_options
    assert next(s for s in controller.controller_button_specs if s.key == "titan_enso_timer_hold").hold
    with raises_key("feature_not_supported"):
        await controller.massage_intensity_up()
    with raises_key("feature_not_supported"):
        await controller.massage_head_toggle()
    client.write_gatt_char.assert_not_awaited()


async def test_manual_setup_will_not_skip_qualification(hass, enable_custom_integrations, monkeypatch):
    from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
    from tests.form_helpers import finish_new_bed

    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    probe = AsyncMock(return_value={"type": "progress"})
    create = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "async_step_setup_progress", probe)
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)

    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Titan by Enso"})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    rejected = await flow.async_step_profile_questions({CONFIRMED_ADDRESS: OTHER_ADDRESS})
    assert rejected["errors"] == {CONFIRMED_ADDRESS: "titan_enso_address_confirmation"}
    probe.assert_not_awaited()

    result = await flow.async_step_profile_questions({CONFIRMED_ADDRESS: ADDRESS.lower()})
    await finish_new_bed(flow, result)
    probe.assert_awaited_once()

    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_titan_enso_receiver"
    assert (await flow.async_step_retry_titan_enso_receiver({"action": "finish"}))["type"] == "form"
    create.assert_not_awaited()

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(
            connected=True, writable_count=1, qualified_keeson_receiver_valid=True,
        ),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "verify_connection"
    assert (await flow.async_step_verify_connection({}))["type"] == "create_entry"
    assert TITAN_RECEIVER.is_confirmed(create.await_args.kwargs["data"], ADDRESS)
