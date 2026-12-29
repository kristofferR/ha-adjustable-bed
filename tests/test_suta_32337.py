"""SUTA Smart Home routes and direct actions through Home Assistant setup."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, services
from custom_components.adjustable_bed.beds.suta import controller as bed
from custom_components.adjustable_bed.codec import suta as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import bed_type_choice, get_bed_type_options
from custom_components.adjustable_bed.errors import BedCommandFailedError
from custom_components.adjustable_bed.pairing import build_pair_entry_data, effective_child_data
from custom_components.adjustable_bed.pairing_candidates import (
    CONF_PAIR_SELECTION,
    encode_pair_selection,
)
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles.suta import (
    FFE0,
    can_start_pair,
    current_route,
    profile_for_name,
    service_for_name,
)
from custom_components.adjustable_bed.redaction import redact_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_snapshot import FakeClock, FakeServices, virtual_time
from tests.form_helpers import finish_new_bed
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE
from tests.suta_32337_vectors import LOCK_KEYS, STANDARD_BUTTONS, TEXT_CLICKS, YOGA_BED_CLICKS
from tests.test_detection import _make_service_info
from tests.test_suta import clock as _suta_clock
from tests.test_suta import make, written

VARIANT = const.SUTA_VARIANT_32337
DOMAIN = const.DOMAIN
LEFT = "AA:BB:CC:DD:EE:01"
RIGHT = "AA:BB:CC:DD:EE:02"
TX = "0000fff2-0000-1000-8000-00805f9b34fb"
RX = "0000fff1-0000-1000-8000-00805f9b34fb"
SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
STOP = b"AT+CTRL=BOTH STOP\r\n"
ROUTES = json.loads((Path(__file__).parent / "fixtures/suta/current_routes.json").read_text())

def _name_for(route: str) -> str:
    return {"~short": "SUTA-", "~fallback": "SUTA-other"}.get(route, route)


def _data(name, address=LEFT, variant=VARIANT):
    return {
        CONF_ADDRESS: address,
        const.CONF_BED_TYPE: const.BED_TYPE_SUTA,
        const.CONF_BLE_DEVICE_NAME: name,
        const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_CONNECTION_MODE: "idle",
        const.CONF_PROTOCOL_VARIANT: variant,
        CONF_NAME: name,
    }


@pytest.mark.parametrize(("mode", "route", "panel"), ROUTES)
async def test_name_selects_the_panel_through_the_factory(mode, route, panel):
    name = _name_for(route)
    paired = mode == "pair"
    assert current_route(name, paired=paired) == route
    _, coordinator = make(name)
    coordinator.entry.data.update(_data(name))
    if paired:
        coordinator.entry.data[const.CONF_SIDE] = const.SIDE_LEFT
    actual = await create_controller(coordinator, "suta", VARIANT, coordinator.client)
    assert actual.configured_profile.key == (panel or "short-name")


@pytest.mark.parametrize(
    ("name", "key"),
    [("SUTA-B201B2", "MattressControllerM500DFragment"),
     ("SUTA-J300_DC2", "MattressControllerJ300Fragment"),
     ("SUTA-M510F_Q", "MattressControllerM510CFragment"),
     ("SUTA-B206E_Q", "MattressControllerB206EFragment")],
)
def test_exact_names_do_not_change_prefix_branches(name, key):
    assert profile_for_name(name, VARIANT).key == key


def test_case_sensitive_services_and_pair_admission_are_separate():
    assert service_for_name("SUTA-CHILD", VARIANT) == FFE0
    assert service_for_name("SUTA-YogaChair", VARIANT) == FFE0
    assert service_for_name("SUTA-YOGACHAIR", VARIANT) == SERVICE
    assert service_for_name("SUTA-CHILD") == SERVICE
    assert can_start_pair("SUTA-J300-Q")
    assert not can_start_pair("SUTA-J300_DC")
    assert not can_start_pair("suta-P200")
    assert current_route("SUTA-replacement", paired=True) == "~fallback"


@pytest.mark.parametrize(("name", "valid"), [
    ("SUTA-F500", True), ("SUTA-YOGABED", True), ("SUTA-DRAWER", False), ("suta-F500", False),
])
async def test_new_app_is_findable_and_its_name_is_saved(hass, name, valid):
    option = bed_type_choice("suta", VARIANT)
    assert any(row == {"value": option, "label": "SUTA Smart Home app (3.23.37)"} for row in get_bed_type_options())
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info(name="Bedroom", address=LEFT)
    flow._new_bed_origin = "discovered"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    result = await flow._async_start_new_bed("suta", VARIANT)
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({const.CONF_BLE_DEVICE_NAME: name})
    if not valid:
        assert result["errors"] == {const.CONF_BLE_DEVICE_NAME: "suta_name"}
        flow._finish_with_verify.assert_not_awaited()
        return
    finished = await finish_new_bed(flow, result, {CONF_NAME: "Bedroom"})
    assert finished["type"] == "create_entry", finished
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[const.CONF_BLE_DEVICE_NAME] == name
    assert resolve_profile_id(saved) == f"suta:{VARIANT}"


def test_pair_keeps_names_and_old_profiles_keep_their_route():
    paired = build_pair_entry_data(_data("SUTA-400i"), _data("SUTA-unknown", RIGHT), name="Bed")
    right = effective_child_data(paired, "right", options={
        const.CONF_BLE_DEVICE_NAME: "SUTA-400i", const.CONF_PROTOCOL_VARIANT: "auto",
    })
    assert right[const.CONF_BLE_DEVICE_NAME] == "SUTA-unknown"
    assert right[const.CONF_PROTOCOL_VARIANT] == VARIANT
    with pytest.raises(ServiceValidationError):
        build_pair_entry_data(_data("SUTA-400i"), _data("SUTA-DRAWER", RIGHT), name="Bed")
    with pytest.raises(ServiceValidationError):
        build_pair_entry_data(_data("SUTA-400i"), _data("SUTA-400i", RIGHT, "auto"), name="Bed")
    assert "reset_on" in profile_for_name("SUTA-B710").commands
    assert "reset_on" not in profile_for_name("SUTA-B710", VARIANT).commands


clock = _suta_clock


@pytest.fixture
def install(hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client):
    async def add(data):
        service = service_for_name(data.get(const.CONF_BLE_DEVICE_NAME, ""), data.get(const.CONF_PROTOCOL_VARIANT))
        mock_bleak_client.services = FakeServices({
            "services": {service: [RX, TX]},
            "properties": {RX: ["notify"], TX: ["write"]},
        })
        entry = MockConfigEntry(
            domain=DOMAIN, version=5, data=data, title=data[CONF_NAME], unique_id=data.get(CONF_ADDRESS),
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        mock_bleak_client.write_gatt_char.reset_mock()
        return entry

    return add


def _entity(hass, entry, key, *, device_id=None):
    return next(row.entity_id for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
                if row.unique_id.endswith("_" + key) and (device_id is None or row.device_id == device_id))


def _device(hass, entry, identifier):
    return next(device.id for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
                if (DOMAIN, identifier) in device.identifiers)


CLICK_PANELS: dict[str, list[tuple[str, bytes, tuple[int, ...]]]] = {}
for _key, _payload, _times, _panels in TEXT_CLICKS:
    for _panel in _panels.split():
        prefix = "" if _panel.endswith("Controller") else "MattressController"
        CLICK_PANELS.setdefault(prefix + _panel + "Fragment", []).append((_key, _payload, _times))


@pytest.mark.parametrize("panel", CLICK_PANELS)
async def test_current_clicks_through_registered_controls(hass, install, clock, mock_bleak_client, panel):
    name = next(_name_for(route) for mode, route, selected in ROUTES if mode == "single" and selected == panel)
    entry = await install(_data(name))
    device = _device(hass, entry, LEFT)
    writes = []

    async def record(characteristic, frame, *, response):
        writes.append((round(clock[0] * 1000), frame))
        assert response is True and characteristic.uuid == TX

    mock_bleak_client.write_gatt_char.side_effect = record
    for action, payload, times in CLICK_PANELS[panel]:
        start = round(clock[0] * 1000)
        writes.clear()
        assert codec.text(payload[:-2].decode()) == payload
        if action in LOCK_KEYS:
            entity = _entity(hass, entry, "suta_lock")
            service = "turn_on" if LOCK_KEYS[action] else "turn_off"
            await hass.services.async_call("switch", service, {"entity_id": entity}, blocking=True)
            assert hass.states.get(entity).state == service.removeprefix("turn_")
        else:
            entity = _entity(hass, entry, STANDARD_BUTTONS.get(action, f"suta_{action}"))
            if hass.states.get(entity) is None:
                # Catalog buttons can be disabled by default. The named action is always available.
                await hass.services.async_call(
                    DOMAIN, "suta", {"device_id": device, "action": action}, blocking=True,
                )
            else:
                await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
        assert writes == [(start + offset, payload) for offset in times]


@pytest.mark.parametrize(("name", "keys"), [
    ("SUTA-N520", ("mode_bed_flat", "ctrl_tl_up", "ctrl_tl_down")),
    ("SUTA-YogaChair", tuple(YOGA_BED_CLICKS)),
    ("SUTA-Flow", tuple(YOGA_BED_CLICKS)),
])
async def test_hidden_and_seating_only_controls_are_absent(hass, install, clock, mock_bleak_client, name, keys):
    entry = await install(_data(name))
    device = _device(hass, entry, LEFT)
    registry = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    absent = [f"suta_{key}" for key in keys]
    if name == "SUTA-N520":
        absent.extend(("preset_flat", "lumbar"))
    assert not any(row.unique_id.endswith(tuple("_" + key for key in absent)) for row in registry)
    for key in keys:
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "suta", {"device_id": device, "action": key}, blocking=True)
    mock_bleak_client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("name", ("SUTA-YOGABED", "SUTA-YOGABED-1"))
async def test_yoga_bed_presets_reach_its_selected_link(hass, install, clock, mock_bleak_client, name):
    entry = await install(_data(name))
    device = _device(hass, entry, LEFT)
    controller = entry_runtime(hass, entry.entry_id).controller
    specs = {spec.key: spec.name for spec in controller.controller_button_specs}
    assert specs["suta_mode_chair"] == "Recliner"
    assert specs["suta_mode_both_pull"] == "Stretch"
    assert service_for_name(name, VARIANT) == FFE0
    for action, frame in YOGA_BED_CLICKS.items():
        entity = _entity(hass, entry, f"suta_{action}")
        for domain, service, fields in (
            ("button", "press", {"entity_id": entity}),
            (DOMAIN, "suta", {"device_id": device, "action": action}),
        ):
            mock_bleak_client.write_gatt_char.reset_mock()
            await hass.services.async_call(domain, service, fields, blocking=True)
            mock_bleak_client.write_gatt_char.assert_awaited_once()
            assert mock_bleak_client.write_gatt_char.call_args.args[1] == frame


async def test_stop_cancels_pending_lock_frame_without_confirming_the_lock(
    hass, install, clock, mock_bleak_client, monkeypatch,
):
    entry = await install(_data("SUTA-B702"))
    entity = _entity(hass, entry, "suta_lock")
    device = _device(hass, entry, LEFT)
    entered = asyncio.Event()
    original_pause = bed.pause
    lock_on = b"AT+SETLOCK=ON\r\n"

    async def hold_second_lock_frame(delay, cancel):
        if any(call.args[1] == lock_on for call in mock_bleak_client.write_gatt_char.call_args_list):
            entered.set()
            await cancel.wait()
            return True
        return await original_pause(delay, cancel)

    await hass.services.async_call("switch", "turn_off", {"entity_id": entity}, blocking=True)
    assert hass.states.get(entity).state == "off"
    mock_bleak_client.write_gatt_char.reset_mock()
    monkeypatch.setattr(bed, "pause", hold_second_lock_frame)
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(hass.services.async_call("switch", "turn_on", {"entity_id": entity}, blocking=True))
        await asyncio.wait_for(entered.wait(), 1)
        await hass.services.async_call(DOMAIN, "suta", {"device_id": device, "action": "both_stop"}, blocking=True)
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [lock_on, STOP, STOP]
    assert hass.states.get(entity).state == "unknown"


@pytest.mark.parametrize("end", ("release", "stop_during_hold", "stop_after_release"))
async def test_short_memory_release_only_recalls_while_the_gesture_owns_the_lane(
    hass, install, mock_bleak_client, monkeypatch, end,
):
    entry = await install(_data("SUTA-J300"))
    runtime = entry_runtime(hass, entry.entry_id)
    controller = runtime.controller
    device = _device(hass, entry, LEFT)
    countdown, recalling, admitted_stop = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original_pause = bed.pause
    original_stop = runtime.command_scheduler.admit_stop

    async def observe_pause(delay, cancel):
        if delay == 6:
            countdown.set()
        if delay == 0:
            recalling.set()
        return await original_pause(delay, cancel)

    def observe_stop(*args, **kwargs):
        task = original_stop(*args, **kwargs)
        admitted_stop.set()
        return task

    monkeypatch.setattr(bed, "pause", observe_pause)
    monkeypatch.setattr(runtime.command_scheduler, "admit_stop", observe_stop)
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(hass.services.async_call(DOMAIN, "hold_control", {
            "device_id": device, "control": "set_mode_both_m1", "duration": 7,
        }, blocking=True))
        await asyncio.wait_for(countdown.wait(), 1)
        if end == "stop_during_hold":
            await hass.services.async_call(DOMAIN, "suta", {"device_id": device, "action": "both_stop"}, blocking=True)
        else:
            async with controller.ble_lock:
                tasks.create_task(hass.services.async_call("button", "press", {
                    "entity_id": _entity(hass, entry, "suta_release"),
                }, blocking=True))
                await asyncio.wait_for(recalling.wait(), 1)
                if end == "stop_after_release":
                    tasks.create_task(hass.services.async_call(
                        DOMAIN, "suta", {"device_id": device, "action": "both_stop"}, blocking=True,
                    ))
                    await asyncio.wait_for(admitted_stop.wait(), 1)
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == (
        [b"AT+MODE=BOTH M1\r\n"] if end == "release" else [STOP] * 3
    )


@pytest.mark.parametrize("interruption", (None, "stop", "replacement", "link_loss"))
async def test_release_after_short_memory_expiry_keeps_the_queued_recall(
    hass, install, mock_bleak_client, mock_establish_connection, monkeypatch, interruption,
):
    entry = await install(_data("SUTA-J300"))
    controller = entry_runtime(hass, entry.entry_id).controller
    device = _device(hass, entry, LEFT)
    recall = b"AT+MODE=BOTH M1\r\n"
    flat = b"AT+MODE=BOTH FLAT\r\n"
    waiting: asyncio.Future[asyncio.Event] = asyncio.get_running_loop().create_future()
    original_send = controller._send

    async def observe_send(link, packet, cancel, **kwargs):
        if packet == recall:
            waiting.set_result(cancel)
        return await original_send(link, packet, cancel, **kwargs)

    async def hold_memory():
        try:
            await hass.services.async_call(DOMAIN, "hold_control", {
                "device_id": device, "control": "set_mode_both_m1", "duration": 0.75,
            }, blocking=True)
        except ConnectionError as err:
            if interruption != "link_loss":
                raise
            assert str(err) == "SUTA physical session changed"

    monkeypatch.setattr(controller, "_send", observe_send)
    async with asyncio.TaskGroup() as tasks, controller.ble_lock:
        tasks.create_task(hold_memory())
        cancel = await asyncio.wait_for(waiting, 2)
        await hass.services.async_call("button", "press", {
            "entity_id": _entity(hass, entry, "suta_release"),
        }, blocking=True)
        if interruption is not None:
            assert not cancel.is_set()
        if interruption == "stop":
            tasks.create_task(hass.services.async_call(
                DOMAIN, "suta", {"device_id": device, "action": "both_stop"}, blocking=True,
            ))
            await asyncio.wait_for(cancel.wait(), 1)
        elif interruption == "replacement":
            tasks.create_task(hass.services.async_call("button", "press", {
                "entity_id": _entity(hass, entry, "preset_flat"),
            }, blocking=True))
            await asyncio.wait_for(cancel.wait(), 1)
        elif interruption == "link_loss":
            mock_bleak_client.is_connected = False
            mock_establish_connection.call_args.kwargs["disconnected_callback"](mock_bleak_client)
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == {
        None: [recall], "stop": [STOP] * 3, "replacement": [flat], "link_loss": [],
    }[interruption]


async def _enable_feedback(hass, entry, *keys):
    entities = {key: _entity(hass, entry, f"suta_{key}") for key in keys}
    registry = er.async_get(hass)
    for entity in entities.values():
        registry.async_update_entity(entity, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert await entry_runtime(hass, entry.entry_id).async_connect()
    return entities


async def test_rbhc_reports_both_displayed_angles_without_a_seek_control(hass, install, clock, mock_bleak_client):
    data = _data("SUTA-RBHC")
    data[const.CONF_DISABLE_ANGLE_SENSING] = False
    entry = await install(data)
    entities = await _enable_feedback(hass, entry, "second_back_angle", "second_foot_angle")
    sender, receive = mock_bleak_client.start_notify.call_args.args
    receive(sender, bytearray.fromhex("aa0023fffd00118000"))
    for key, value in (("second_back_angle", "-3"), ("second_foot_angle", "-32768")):
        state = hass.states.get(entities[key])
        assert state.state == value and state.attributes["unit_of_measurement"] == "°"
    controller = entry_runtime(hass, entry.entry_id).controller
    assert controller.position_number_specs == ()
    await controller.stop_notify()
    # A callback from the old subscription cannot bring its state back.
    receive(sender, bytearray.fromhex("aa0023fffd00118000"))
    assert all(hass.states.get(entity).state == "unknown" for entity in entities.values())


async def test_moon_chart_temperature_and_leak_feedback(hass, install, clock, mock_bleak_client):
    entry = await install(_data("SUTA-MOON"))
    entities = await _enable_feedback(
        hass, entry, "left_pressure", "right_pressure", "left_airbag_leak",
        "right_airbag_leak", "mattress_temperature",
    )
    sender, receive = mock_bleak_client.start_notify.call_args.args
    mock_bleak_client.write_gatt_char.reset_mock()
    receive(sender, bytearray.fromhex("53598888000b024120000041360000ff005443"))
    right = hass.states.get(entities["right_pressure"])
    assert right.state == "reported"
    assert "unit_of_measurement" not in right.attributes
    assert right.attributes["suta_right_pressure_chart"] == {
        "readings": ("low", "11.38"), "back": "11.38",
    }
    assert hass.states.get(entities["left_pressure"]).state == "unknown"
    receive(sender, bytearray.fromhex("5359978c000202ff005443"))
    receive(sender, bytearray.fromhex("5359978c00020103005443"))
    assert hass.states.get(entities["right_airbag_leak"]).state == "-1"
    assert hass.states.get(entities["left_airbag_leak"]).state == "3"
    receive(sender, bytearray.fromhex("5359970a00050141c20000005443"))
    receive(sender, bytearray.fromhex("5359978a000502c1ce0000005443"))
    temperature = hass.states.get(entities["mattress_temperature"])
    assert temperature.state == "-25.8" and temperature.attributes["suta_temperature_side"] == "right"

    controller = entry_runtime(hass, entry.entry_id).controller
    public = redact_data(controller.protocol_diagnostics)
    assert public["observations"]["side_2_pressure"] == "<tuple>"
    receive(sender, bytearray.fromhex("5359960100020201485443"))
    assert hass.states.get(entities["right_pressure"]).state == "cleared"
    assert hass.states.get(entities["left_pressure"]).state == "unknown"
    mock_bleak_client.write_gatt_char.assert_not_called()


async def test_temp_signed_feedback_and_explicit_timer_selection(hass, install, clock, mock_bleak_client):
    entry = await install(_data("SUTA-TEMP"))
    entities = await _enable_feedback(
        hass, entry, "left_current_temperature", "right_current_temperature", "low_water",
        "left_reported_setpoint", "right_reported_setpoint", "left_circulation", "right_circulation",
    )
    left_timer = _entity(hass, entry, "suta_left_heating_timer")
    right_timer = _entity(hass, entry, "suta_right_heating_timer")
    sender, receive = mock_bleak_client.start_notify.call_args.args
    mock_bleak_client.write_gatt_char.reset_mock()
    receive(sender, bytearray.fromhex("5359a1850009fafd191f060780ffff005443"))
    receive(sender, bytearray.fromhex("5359a2810002f819005443"))
    receive(sender, bytearray.fromhex("5359a2830002ff01005443"))
    for key, expected in {
        "left_current_temperature": "-8", "right_current_temperature": "25",
        "left_reported_setpoint": "-3", "right_reported_setpoint": "31",
        "left_circulation": "low", "right_circulation": "high", "low_water": "on",
    }.items():
        assert hass.states.get(entities[key]).state == expected
    assert hass.states.get(_entity(hass, entry, "suta_heating")).state == "on"
    assert hass.states.get(_entity(hass, entry, "suta_heating_light")).state == "on"
    assert hass.states.get(left_timer).state == "6 h"
    assert hass.states.get(right_timer).state == "unknown"
    receive(sender, bytearray.fromhex("5359a282000100005443"))
    receive(sender, bytearray.fromhex("5359a28300020000005443"))
    assert hass.states.get(entities["low_water"]).state == "off"
    assert hass.states.get(entities["left_circulation"]).state == "normal"
    mock_bleak_client.write_gatt_char.assert_not_called()

    await hass.services.async_call(
        "select", "select_option", {"entity_id": right_timer, "option": "10 h"}, blocking=True,
    )
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
        bytes.fromhex("5359a1040002020a5f5443"),
    ]
    receive(sender, bytearray.fromhex("5359a1840002020a005443"))
    assert hass.states.get(right_timer).state == "10 h"
    assert hass.states.get(left_timer).state == "6 h"


@pytest.mark.parametrize(("name", "panel_stop"), [("SUTA-A810", False), ("SUTA-F500", True)])
async def test_signed_stop_binding_and_gear_through_entities(hass, install, clock, mock_bleak_client, name, panel_stop):
    entry = await install(_data(name))
    controller = entry_runtime(hass, entry.entry_id).controller
    assert isinstance(controller, bed.SutaController)

    registry = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert any(row.unique_id.endswith("_suta_panel_stop") for row in registry) is panel_stop
    assert not any(row.unique_id.endswith("_suta_massage_off") for row in registry)
    if panel_stop:
        await hass.services.async_call("button", "press", {"entity_id": _entity(hass, entry, "suta_panel_stop")}, blocking=True)
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [STOP]
    for zone in ("head", "foot"):
        await hass.services.async_call("number", "set_value", {
            "entity_id": _entity(hass, entry, f"massage_{zone}_intensity"), "value": 1,
        }, blocking=True)
    mock_bleak_client.write_gatt_char.reset_mock()
    await hass.services.async_call("number", "set_value", {
        "entity_id": _entity(hass, entry, "massage_intensity"), "value": 0,
    }, blocking=True)
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
        b"AT+MASS=BOTH HEAD LV00\r\n", b"AT+MASS=BOTH FOOT LV00\r\n",
    ]


async def test_fan_timer_and_level_reach_the_receiver(hass, install, clock, mock_bleak_client):
    entry = await install(_data("SUTA-F260"))
    await hass.services.async_call("number", "set_value", {
        "entity_id": _entity(hass, entry, "suta_fan_back_timer"), "value": 5,
    }, blocking=True)
    mock_bleak_client.write_gatt_char.assert_not_called()
    await hass.services.async_call("number", "set_value", {
        "entity_id": _entity(hass, entry, "suta_fan_back_level"), "value": 3,
    }, blocking=True)
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
        b"AT+FUN=BACK 3\r\n", b"AT+FUN=BACKTIME 005\r\n",
    ] * 3


@pytest.mark.parametrize("delivered_stop", [True, False])
async def test_fan_stop_restores_only_levels_that_were_not_stopped(
    hass, install, clock, mock_bleak_client, delivered_stop,
):
    entry = await install(_data("SUTA-F260"))
    device = _device(hass, entry, LEFT)

    async def fan_action(action, suffix=""):
        await hass.services.async_call(
            DOMAIN, "suta", {"device_id": device, "action": action, "suffix": suffix}, blocking=True,
        )

    await fan_action("fan_direction_up")
    await fan_action("fan_back_timer", "005")
    await fan_action("fan_back_level", "3")
    await fan_action("fan_waist_level", "2")
    mock_bleak_client.write_gatt_char.reset_mock()
    failed = BleakError("stop repeat failed")
    mock_bleak_client.write_gatt_char.side_effect = [failed, None, None] if delivered_stop else [failed] * 3
    with pytest.raises(BedCommandFailedError):
        await fan_action("fan_stop")
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
        b"AT+FUN=BOTH ALL DT0\r\n",
    ] * 3
    if delivered_stop:
        assert float(hass.states.get(_entity(hass, entry, "suta_fan_back_level")).state) == 0
        assert float(hass.states.get(_entity(hass, entry, "suta_fan_waist_level")).state) == 0

    runtime = entry_runtime(hass, entry.entry_id)
    old = runtime.controller
    mock_bleak_client.write_gatt_char.side_effect = None
    mock_bleak_client.write_gatt_char.reset_mock()
    await runtime.async_disconnect()
    assert await runtime.async_connect()
    assert runtime.controller is not old
    packets = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
    if delivered_stop:
        assert packets == [b"AT+FUN=MODE DOWN\r\n"] * 3
        assert float(hass.states.get(_entity(hass, entry, "suta_fan_back_timer")).state) == 5
    else:
        assert packets == [
            b"AT+FUN=MODE UP\r\n", b"AT+FUN=BACK 3\r\n", b"AT+FUN=BACKTIME 005\r\n",
            b"AT+FUN=WAIST 2\r\n", b"AT+FUN=WAISTTIME 120\r\n",
        ] * 3


@pytest.mark.parametrize("failure", ["level", "timer", "direction"])
async def test_fan_reconnect_uses_delivered_settings(hass, install, clock, mock_bleak_client, failure):
    entry = await install(_data("SUTA-F260"))
    device = _device(hass, entry, LEFT)

    async def fan_action(action, suffix=""):
        await hass.services.async_call(
            DOMAIN, "suta", {"device_id": device, "action": action, "suffix": suffix}, blocking=True,
        )

    await fan_action("fan_back_timer", "005")
    await fan_action("fan_back_level", "3")
    write = mock_bleak_client.write_gatt_char
    write.reset_mock()

    async def fail_one_burst(_characteristic, frame, **_):
        if (failure == "timer" and b"BACKTIME" in frame) or (
            failure in ("level", "direction") and write.call_count == 1
        ):
            raise BleakError("fan write failed")

    write.side_effect = fail_one_burst
    with pytest.raises(BedCommandFailedError):
        if failure == "direction":
            await fan_action("fan_direction_up")
        else:
            await fan_action("fan_back_level", "0")
    assert write.call_count == (3 if failure == "direction" else 6)

    runtime = entry_runtime(hass, entry.entry_id)
    write.side_effect = None
    write.reset_mock()
    await runtime.async_disconnect()
    assert await runtime.async_connect()
    restored = [call.args[1] for call in write.call_args_list]
    if failure == "direction":
        assert restored == [b"AT+FUN=MODE UP\r\n", b"AT+FUN=BACK 3\r\n", b"AT+FUN=BACKTIME 005\r\n"] * 3
    else:
        assert restored == [b"AT+FUN=MODE DOWN\r\n", b"AT+FUN=BACK 0\r\n", b"AT+FUN=BACKTIME 005\r\n"] * 3


@pytest.mark.parametrize("stop_all", [False, True])
async def test_fan_setting_survives_link_loss_after_a_reconnect(
    hass, install, clock, mock_bleak_client, mock_establish_connection, stop_all,
):
    entry = await install(_data("SUTA-F260"))
    runtime = entry_runtime(hass, entry.entry_id)
    slider = _entity(hass, entry, "suta_fan_back_level")
    await hass.services.async_call("number", "set_value", {"entity_id": slider, "value": 3}, blocking=True)
    initial = runtime.controller
    await runtime.async_disconnect()
    assert await runtime.async_connect()
    assert runtime.controller is not initial
    completed_frame = b"AT+FUN=BOTH ALL DT0\r\n" if stop_all else b"AT+FUN=BACK 0\r\n"
    callback = mock_establish_connection.call_args.kwargs["disconnected_callback"]

    async def drop_at_delivery(_characteristic, frame, **_):
        assert frame == completed_frame
        mock_bleak_client.is_connected = False
        callback(mock_bleak_client)

    write = mock_bleak_client.write_gatt_char
    write.reset_mock()
    write.side_effect = drop_at_delivery
    with pytest.raises(ConnectionError, match="SUTA physical session changed"):
        if stop_all:
            await hass.services.async_call(DOMAIN, "suta", {
                "device_id": _device(hass, entry, LEFT), "action": "fan_stop",
            }, blocking=True)
        else:
            await hass.services.async_call("number", "set_value", {"entity_id": slider, "value": 0}, blocking=True)
    assert [call.args[1] for call in write.call_args_list] == [completed_frame]
    assert not runtime.is_connected
    assert float(hass.states.get(slider).state) == 0

    write.side_effect = None
    write.reset_mock()
    assert await runtime.async_connect()
    restored = [b"AT+FUN=MODE DOWN\r\n"]
    if not stop_all:
        restored += [b"AT+FUN=BACK 0\r\n", b"AT+FUN=BACKTIME 120\r\n"]
    assert [call.args[1] for call in write.call_args_list] == restored * 3
    assert float(hass.states.get(slider).state) == 0


@pytest.mark.parametrize("variant", ["auto", VARIANT])
async def test_moon_automatic_feedback_during_write_stands(hass, install, clock, mock_bleak_client, variant):
    entry = await install(_data("SUTA-MOON", variant=variant))
    sender, callback = mock_bleak_client.start_notify.call_args.args
    # The full-state report has the left automatic adjustment unchecked.
    report = codec.from_prefix(bytes.fromhex("5359970d000800020a0100020a00"))

    async def report_during_write(_characteristic, _frame, **_):
        callback(sender, bytearray(report))

    mock_bleak_client.write_gatt_char.side_effect = report_during_write
    await hass.services.async_call("switch", "turn_on", {
        "entity_id": _entity(hass, entry, "suta_automatic_adjustment_1"),
    }, blocking=True)
    mock_bleak_client.write_gatt_char.assert_awaited_once()
    assert mock_bleak_client.write_gatt_char.call_args.args[1] == codec.binary(0x97, 0x0B, bytes((1, 1)))
    assert hass.states.get(_entity(hass, entry, "suta_automatic_adjustment_1")).state == "off"


@pytest.mark.parametrize(("pulses", "lateness", "moves", "release_at"), [
    (1, 0.003, True, 0.35),
    (1, 0.151, False, 0.351),
    (2, 0.003, True, 0.3),
])
async def test_u600_short_tap_keeps_the_delayed_first_frame_inside_the_gesture(
    hass, install, mock_bleak_client, monkeypatch, pulses, lateness, moves, release_at,
):
    entry = await install({**_data("SUTA-U600"), const.CONF_MOTOR_PULSE_COUNT: pulses})
    clock = FakeClock()
    pause = bed.pause
    release = bed.SutaController._release
    delayed = False
    frames = []
    release_starts = []

    async def late_wakeup(delay, cancel):
        nonlocal delayed
        if delay > 0 and not delayed:
            delayed = True
            delay += lateness
        return await pause(delay, cancel)

    async def record(_characteristic, frame, **_):
        frames.append((clock.now, frame))

    async def record_release(controller, link):
        release_starts.append(clock.now)
        await release(controller, link)

    monkeypatch.setattr(bed, "monotonic", clock.time)
    monkeypatch.setattr(bed, "pause", late_wakeup)
    monkeypatch.setattr(bed.SutaController, "_release", record_release)
    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_time(clock):
        await hass.services.async_call(DOMAIN, "suta", {
            "device_id": _device(hass, entry, LEFT), "action": "ctrl_back_up",
        }, blocking=True)
    motion = [b"AT+CTRL=BOTH BACK UP\r\n"] if moves else []
    assert [frame for _, frame in frames] == motion + [STOP] * 3
    if moves:
        assert frames[0][0] == pytest.approx(0.2 + lateness)
    assert release_starts == pytest.approx([release_at])
    assert [at for at, _ in frames[-3:]] == pytest.approx([release_at + offset for offset in (0.2, 0.4, 0.6)])


@pytest.mark.parametrize("reconnect", [False, True])
async def test_adaptive_stiffness_rechecks_the_preflight_session(
    hass, install, clock, monkeypatch, mock_bleak_client, reconnect,
):
    entry = await install(_data("SUTA-MOON"))
    runtime = entry_runtime(hass, entry.entry_id)
    device = _device(hass, entry, LEFT)

    def report(mode):
        sender, notify = mock_bleak_client.start_notify.call_args.args
        notify(sender, bytearray.fromhex(mode))

    mode_4 = "53599704000201034d5443"
    mode_5 = "53599705000201034e5443"
    report(mode_4)
    old = runtime.controller
    if reconnect:
        execute = services._execute_preflighted

        async def changed_after_preflight(*args, **kwargs):
            await runtime.async_disconnect()
            assert await runtime.async_connect()
            assert runtime.controller is not old
            report(mode_4)
            mock_bleak_client.write_gatt_char.reset_mock()
            await execute(*args, **kwargs)

        monkeypatch.setattr(services, "_execute_preflighted", changed_after_preflight)
    else:
        send = old._send

        async def changed_before_write(*args, **kwargs):
            report(mode_5)
            return await send(*args, **kwargs)

        monkeypatch.setattr(old, "_send", changed_before_write)
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError) as rejected:
        await hass.services.async_call(DOMAIN, "suta", {
            "device_id": device, "action": "adaptive_4_stiff", "logical_side": "left",
        }, blocking=True)
    if reconnect:
        assert rejected.value.translation_key == "bed_changed"
    else:
        assert "adaptive mode" in str(rejected.value)
    mock_bleak_client.write_gatt_char.assert_not_called()


async def test_alarm_delete_requires_confirmation_and_a_valid_time(hass, install, clock, mock_bleak_client):
    entry = await install(_data("SUTA-F500"))
    device = _device(hass, entry, LEFT)
    data = {"device_id": device, "action": "delete_alarm", "suffix": "20635"}
    for fields in (data, {**data, "confirmed": True, "suffix": "22460"}):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "suta", fields, blocking=True)
    mock_bleak_client.write_gatt_char.assert_not_called()
    await hass.services.async_call(DOMAIN, "suta", {**data, "confirmed": True}, blocking=True)
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
        b"AT+DA=02063501\r\n",
    ] * 3 + [b"AT+GA\r\n"] * 3


@pytest.fixture
def paired_clients(mock_establish_connection, mock_async_ble_device_from_address):
    clients = {address: MagicMock(spec=BleakClient) for address in (LEFT, RIGHT)}
    services = FakeServices({"services": {SERVICE: [RX, TX]}, "properties": {RX: ["notify"], TX: ["write"]}})
    for client in clients.values():
        client.services = services
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
    mock_async_ble_device_from_address.side_effect = lambda hass, address, **_: BLEDevice(
        address, "Receiver", {"source": "local"},
    )

    async def connect(_class, device, _name, **_):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect
    return clients


@pytest.mark.parametrize("stop_right", (False, True))
@pytest.mark.parametrize(("action", "frame"), [
    ("mode_flat", b"AT+MODE=BOTH FLAT\r\n"),
    ("mode_both_m1", b"AT+MODE=BOTH M1\r\n"),
])
async def test_suta_stop_invalidates_preflight_on_each_address(
    hass, install, clock, paired_clients, monkeypatch, stop_right, action, frame,
):
    left = await install(_data("SUTA-J200"))
    right = await install(_data("SUTA-J300", RIGHT))
    ids = [_device(hass, left, LEFT), _device(hass, right, RIGHT)]
    left_runtime = entry_runtime(hass, left.entry_id)
    right_runtime = entry_runtime(hass, right.entry_id)
    before = left_runtime.stop_epoch, right_runtime.stop_epoch
    preflight = services._preflight_each
    waiting, ready = asyncio.Event(), asyncio.Event()

    async def pause_first_preflight(*args, **kwargs):
        if not waiting.is_set():
            waiting.set()
            await ready.wait()
        return await preflight(*args, **kwargs)

    for client in paired_clients.values():
        client.write_gatt_char.reset_mock()
    monkeypatch.setattr(services, "_preflight_each", pause_first_preflight)
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(hass.services.async_call(
            DOMAIN, "suta", {"device_id": ids, "action": action}, blocking=True,
        ))
        await asyncio.wait_for(waiting.wait(), 1)
        await hass.services.async_call(
            DOMAIN, "suta", {"device_id": ids if stop_right else ids[:1], "action": "both_stop"}, blocking=True,
        )
        ready.set()
    assert (left_runtime.stop_epoch, right_runtime.stop_epoch) == (before[0] + 1, before[1] + stop_right)
    assert [call.args[1] for call in paired_clients[LEFT].write_gatt_char.call_args_list] == [STOP] * 2
    assert [call.args[1] for call in paired_clients[RIGHT].write_gatt_char.call_args_list] == (
        [STOP] * 3 if stop_right else [frame]
    )


@pytest.mark.parametrize("entity_stop", (False, True))
async def test_panel_stop_preserves_its_single_frame_and_invalidates_preflight(
    hass, install, clock, mock_bleak_client, monkeypatch, entity_stop,
):
    entry = await install(_data("SUTA-J300_DC"))
    device = _device(hass, entry, LEFT)
    runtime = entry_runtime(hass, entry.entry_id)
    before = runtime.stop_epoch
    preflight = services._preflight_each
    waiting, ready = asyncio.Event(), asyncio.Event()

    async def pause_first_preflight(*args, **kwargs):
        if not waiting.is_set():
            waiting.set()
            await ready.wait()
        return await preflight(*args, **kwargs)

    monkeypatch.setattr(services, "_preflight_each", pause_first_preflight)
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(hass.services.async_call(
            DOMAIN, "suta", {"device_id": device, "action": "mode_flat"}, blocking=True,
        ))
        await asyncio.wait_for(waiting.wait(), 1)
        if entity_stop:
            await hass.services.async_call(
                "button", "press", {"entity_id": _entity(hass, entry, "suta_panel_stop")}, blocking=True,
            )
        else:
            await hass.services.async_call(
                DOMAIN, "suta", {"device_id": device, "action": "panel_stop"}, blocking=True,
            )
        ready.set()
    assert runtime.stop_epoch == before + 1
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [STOP]


async def test_sequential_pair_suta_stop_sends_each_mixed_panel_release(
    hass, install, clock, paired_clients,
):
    data = build_pair_entry_data(_data("SUTA-J300"), _data("SUTA-400i", RIGHT), name="Paired bed")
    data[CONF_PAIR_CONNECTION_MODE] = const.PAIR_CONNECTION_MODE_SEQUENTIAL
    entry = await install(data)
    device = _device(hass, entry, data[const.CONF_PAIR_ID])
    for client in paired_clients.values():
        client.write_gatt_char.reset_mock()
    await hass.services.async_call(DOMAIN, "suta", {"device_id": device, "action": "both_stop"}, blocking=True)
    for client in paired_clients.values():
        assert [call.args[1] for call in client.write_gatt_char.call_args_list] == [STOP]


@pytest.mark.parametrize(("active_side", "action", "side"), [
    ("left", "panel_button", None),
    ("right", "panel_stop", None),
    ("right", "panel_stop", "right"),
    ("left", "both_stop", None),
    ("right", "both_stop", None),
])
async def test_active_sequential_release_does_not_consume_panel_stop(
    hass, install, clock, paired_clients, active_side, action, side,
):
    data = build_pair_entry_data(_data("SUTA-400i"), _data("SUTA-U600", RIGHT), name="Paired bed")
    data[CONF_PAIR_CONNECTION_MODE] = const.PAIR_CONNECTION_MODE_SEQUENTIAL
    entry = await install(data)
    device = _device(hass, entry, data[const.CONF_PAIR_ID])
    pair = entry_runtime(hass, entry.entry_id)
    active_address = LEFT if active_side == "left" else RIGHT
    moving = b"AT+CTRL=BOTH BACK UP\r\n"
    head_off = b"AT+MASS=BOTH HEAD DT00\r\n"
    foot_off = b"AT+MASS=BOTH FOOT DT00\r\n"
    panel_frames = [STOP, STOP, head_off, STOP, head_off, foot_off, head_off, foot_off, foot_off]
    writing, settle = asyncio.Event(), asyncio.Event()

    async def write(_characteristic, packet, **_):
        if packet == moving:
            writing.set()
            await settle.wait()

    for client in paired_clients.values():
        client.write_gatt_char.reset_mock()
    paired_clients[active_address].write_gatt_char.side_effect = write
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(hass.services.async_call(DOMAIN, "suta", {
            "device_id": device, "action": "ctrl_back_up", "side": active_side,
        }, blocking=True))
        await asyncio.wait_for(writing.wait(), 1)
        cancel = pair.child_for_side(active_side).command_scheduler.active.context.cancel_event
        if action == "panel_button":
            entity = _entity(hass, entry, "suta_panel_stop_both", device_id=device)
            tasks.create_task(hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True))
        else:
            request = {"device_id": device, "action": action}
            if side is not None:
                request["side"] = side
            tasks.create_task(hass.services.async_call(DOMAIN, "suta", request, blocking=True))
        await asyncio.wait_for(cancel.wait(), 1)
        settle.set()

    for address, client in paired_clients.items():
        if address == active_address:
            expected = [moving, STOP]
            if action != "both_stop":
                expected += panel_frames
        elif side is not None:
            expected = []
        else:
            expected = [STOP] if action == "both_stop" else panel_frames
        assert [call.args[1] for call in client.write_gatt_char.call_args_list] == expected


async def test_pair_flow_dispatches_the_left_panel_only_for_the_parent(
    hass, install, clock, paired_clients, monkeypatch,
):
    clients = paired_clients
    left = await install(_data("SUTA-400i"))
    right = await install(_data("SUTA-other", RIGHT))
    flow = hass.config_entries.flow
    start = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    form = await flow.async_configure(start["flow_id"], {CONF_ADDRESS: "pair_beds"})
    assert form["step_id"] == "pair_beds"
    result = await flow.async_configure(form["flow_id"], {
        CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id),
        CONF_NAME: "Paired bed",
    })
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    pair = result["result"]
    paired = entry_runtime(hass, pair.entry_id)
    assert paired.child_for_side("left").capability_controller.profile.key == "MattressControllerB803DoubleFragment"
    assert paired.child_for_side("right").capability_controller.profile.key == "MattressControllerJ300DoubleFragment"

    parent = _device(hass, pair, pair.data[const.CONF_PAIR_ID])
    registry = dr.async_get(hass)
    child = registry.async_get_child_device_by_identifier((DOMAIN, LEFT), pair.entry_id).id
    unsupported_child = registry.async_get_child_device_by_identifier((DOMAIN, RIGHT), pair.entry_id).id
    for client in clients.values():
        client.write_gatt_char.reset_mock()

    async def recall(device_id):
        await hass.services.async_call(DOMAIN, "suta", {"device_id": device_id, "action": "mode_both_m3"}, blocking=True)

    with pytest.raises(ServiceValidationError):
        await recall(unsupported_child)
    for client in clients.values():
        client.write_gatt_char.assert_not_called()
    await recall(child)
    recall_frames = [b"AT+MODE=BOTH M3\r\n"] * 3
    assert [call.args[1] for call in clients[LEFT].write_gatt_char.call_args_list] == recall_frames
    clients[RIGHT].write_gatt_char.assert_not_called()
    clients[LEFT].write_gatt_char.reset_mock()
    await recall(parent)
    for client in clients.values():
        assert [call.args[1] for call in client.write_gatt_char.call_args_list] == recall_frames
        client.write_gatt_char.reset_mock()

    right_runtime = paired.child_for_side("right")
    started, unblock, queued = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original_prepare = right_runtime.async_prepare_command_operation

    async def busy_write(_characteristic, frame, **_):
        if frame == b"AT+MODE=BOTH M1\r\n" and not started.is_set():
            started.set()
            await unblock.wait()

    async def prepare(*args, **kwargs):
        handle = await original_prepare(*args, **kwargs)
        queued.set()
        return handle

    clients[RIGHT].write_gatt_char.side_effect = busy_write
    monkeypatch.setattr(right_runtime, "async_prepare_command_operation", prepare)
    async with asyncio.TaskGroup() as group:
        group.create_task(right_runtime.async_execute_controller_command(
            lambda controller: controller.action("mode_both_m1"), cancel_running=False,
        ))
        await asyncio.wait_for(started.wait(), 1)
        group.create_task(recall(parent))
        await asyncio.wait_for(queued.wait(), 1)
        assert right_runtime.command_scheduler.has_pending
        unblock.set()
    assert [call.args[1] for call in clients[LEFT].write_gatt_char.call_args_list] == recall_frames
    assert [call.args[1] for call in clients[RIGHT].write_gatt_char.call_args_list] == [
        b"AT+MODE=BOTH M1\r\n",
    ] + recall_frames
    for client in clients.values():
        client.write_gatt_char.side_effect = None
        client.write_gatt_char.reset_mock()

    await hass.services.async_call(DOMAIN, "suta", {"device_id": parent, "action": "ctrl_back_up"}, blocking=True)
    for client in clients.values():
        packets = [call.args[1] for call in client.write_gatt_char.call_args_list]
        assert packets[-1] == STOP
        assert packets[:-1] and set(packets[:-1]) == {b"AT+CTRL=BOTH BACK UP\r\n"}

    writes = []

    async def delayed_frame(_characteristic, frame, **_):
        writes.append((clock[0], frame))
        clock[0] += .001

    clients[RIGHT].write_gatt_char.side_effect = delayed_frame
    await hass.services.async_call(DOMAIN, "hold_control", {
        "device_id": unsupported_child, "control": "ctrl_back_up", "duration": .15,
    }, blocking=True)
    assert [frame for _, frame in writes] == [b"AT+CTRL=BOTH BACK UP\r\n", STOP]
    assert writes[-1][0] - writes[0][0] == pytest.approx(.15)


@pytest.mark.parametrize("parent", [False, True])
async def test_sequential_pair_retains_massage_duty_across_links(hass, install, clock, paired_clients, parent):
    data = build_pair_entry_data(_data("SUTA-400i"), _data("SUTA-U600", RIGHT), name="Paired bed")
    data[CONF_PAIR_CONNECTION_MODE] = const.PAIR_CONNECTION_MODE_SEQUENTIAL
    entry = await install(data)
    runtime = entry_runtime(hass, entry.entry_id)
    assert runtime.connection_mode == const.PAIR_CONNECTION_MODE_SEQUENTIAL
    registry = dr.async_get(hass)
    right = registry.async_get_child_device_by_identifier((DOMAIN, RIGHT), entry.entry_id).id
    target = _device(hass, entry, data[const.CONF_PAIR_ID]) if parent else right
    head = _entity(hass, entry, "massage_head_intensity", device_id=right)
    overall = _entity(hass, entry, "massage_intensity", device_id=right)

    async def set_level(slider, action, level, suffix):
        if parent:
            await hass.services.async_call(
                DOMAIN, "suta", {"device_id": target, "action": action, "suffix": suffix}, blocking=True,
            )
        else:
            await hass.services.async_call("number", "set_value", {"entity_id": slider, "value": level}, blocking=True)
        assert not runtime.child_for_side("right").is_connected
        assert float(hass.states.get(slider).state) == level

    await set_level(head, "mass_head_dt", 1, "20")
    await set_level(overall, "mass_head_lv", 1, "10")
    assert float(hass.states.get(head).state) == 1
    duty = [b"AT+MASS=BOTH HEAD DT20\r\n"] * 3
    level = b"AT+MASS=BOTH HEAD LV10\r\n"
    assert [call.args[1] for call in paired_clients[RIGHT].write_gatt_char.call_args_list] == duty + [level] * (
        3 if parent else 1
    )
    assert [call.args[1] for call in paired_clients[LEFT].write_gatt_char.call_args_list] == (
        duty + [level] * 3 if parent else []
    )
    await set_level(head, "mass_head_dt", 0, "00")
    assert hass.states.get(overall).state == "unavailable"
    for client in paired_clients.values():
        client.write_gatt_char.reset_mock()
    await hass.services.async_call(DOMAIN, "suta", {
        "device_id": target, "action": "mass_head_lv", "suffix": "20",
    }, blocking=True)
    for client in paired_clients.values():
        client.write_gatt_char.assert_not_called()
    assert hass.states.get(overall).state == "unavailable"


@pytest.mark.parametrize("activate", [False, True])
async def test_pair_resolves_massage_zones_after_queued_duty_change(
    hass, install, clock, paired_clients, monkeypatch, activate,
):
    data = build_pair_entry_data(_data("SUTA-400i"), _data("SUTA-U600", RIGHT), name="Paired bed")
    data[CONF_PAIR_CONNECTION_MODE] = const.PAIR_CONNECTION_MODE_CONCURRENT
    entry = await install(data)
    parent = _device(hass, entry, data[const.CONF_PAIR_ID])

    async def action(key, suffix):
        await hass.services.async_call(
            DOMAIN, "suta", {"device_id": parent, "action": key, "suffix": suffix}, blocking=True,
        )

    await action("mass_foot_dt", "20")
    if not activate:
        await action("mass_head_dt", "20")
    for client in paired_clients.values():
        client.write_gatt_char.reset_mock()

    entered, queued, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    execute = services._execute_preflighted

    async def delayed_write(_characteristic, _frame, **_):
        if not entered.is_set():
            entered.set()
            await release.wait()

    async def execute_level(*args, **kwargs):
        queued.set()
        await execute(*args, **kwargs)

    paired_clients[LEFT].write_gatt_char.side_effect = delayed_write
    async with asyncio.TaskGroup() as group:
        group.create_task(action("mass_head_dt", "20" if activate else "00"))
        await asyncio.wait_for(entered.wait(), 1)
        monkeypatch.setattr(services, "_execute_preflighted", execute_level)
        level = group.create_task(action("mass_head_lv", "10"))
        await asyncio.wait_for(queued.wait(), 1)
        assert not level.done()
        release.set()
    for client in paired_clients.values():
        frames = [call.args[1] for call in client.write_gatt_char.call_args_list]
        assert frames.count(b"AT+MASS=BOTH HEAD LV10\r\n") == (3 if activate else 0)
        assert frames.count(b"AT+MASS=BOTH FOOT LV10\r\n") == 3


async def test_current_writer_uses_the_selected_characteristics_capability(clock):
    _, coordinator = make("SUTA-F500")
    ctrl = await create_controller(coordinator, "suta", VARIANT, coordinator.client)
    coordinator.controller = ctrl
    await ctrl.start_notify()
    await ctrl.action("panel_stop")
    assert written(coordinator) == [STOP]
    assert coordinator.client.write_gatt_char.call_args.kwargs == {"response": False}


@pytest.mark.parametrize(("model", "latency_ms", "expected_ms"), [
    ("SUTA-B207", 290, [6000, 6290]),
    ("SUTA-B702", 290, [6000, 6290]),
    ("SUTA-J200", 65, [6000, 6200]),
    ("SUTA-B207", 400, [6000]),
])
async def test_finite_memory_save_uses_fixed_cadence_before_its_deadline(
    hass, install, clock, mock_bleak_client, model, latency_ms, expected_ms,
):
    entry = await install(_data(model))
    device = _device(hass, entry, LEFT)
    save = b"AT+SETMODE=BOTH M1\r\n"
    started = clock[0]
    writes = []

    async def write(_characteristic, frame, **_):
        writes.append((round((clock[0] - started) * 1000), frame))
        if len(writes) == 1:
            clock[0] += latency_ms / 1000

    mock_bleak_client.write_gatt_char.side_effect = write
    await hass.services.async_call(DOMAIN, "hold_control", {
        "device_id": device, "control": "set_mode_both_m1", "duration": 6.4,
    }, blocking=True)
    assert writes == [(stamp, save) for stamp in expected_ms]


async def test_stop_while_finite_memory_save_is_in_flight(hass, install, clock, mock_bleak_client):
    entry = await install(_data("SUTA-B207"))
    device = _device(hass, entry, LEFT)
    runtime = entry_runtime(hass, entry.entry_id)
    save = b"AT+SETMODE=BOTH M1\r\n"
    writing, settle = asyncio.Event(), asyncio.Event()

    async def write(_characteristic, frame, **_):
        if frame == save:
            writing.set()
            await settle.wait()

    mock_bleak_client.write_gatt_char.side_effect = write
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(hass.services.async_call(DOMAIN, "hold_control", {
            "device_id": device, "control": "set_mode_both_m1", "duration": 6.4,
        }, blocking=True))
        await asyncio.wait_for(writing.wait(), 1)
        cancel = runtime.command_scheduler.active.context.cancel_event
        tasks.create_task(hass.services.async_call(DOMAIN, "suta", {
            "device_id": device, "action": "both_stop",
        }, blocking=True))
        await asyncio.wait_for(cancel.wait(), 1)
        settle.set()
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [save, STOP, STOP]


@pytest.mark.parametrize("finite", [True, False], ids=["hold", "dedicated"])
async def test_six_frame_save_under_radio_latency(clock, finite):
    _, coordinator = make("SUTA-J300")
    ctrl = await create_controller(coordinator, "suta", VARIANT, coordinator.client)
    coordinator.controller = ctrl
    await ctrl.start_notify()
    stamps = []

    async def delayed_write(*args, **kwargs):
        stamps.append(clock[0])
        clock[0] += 0.25

    coordinator.client.write_gatt_char.side_effect = delayed_write
    if finite:
        await ctrl.hold_control("set_mode_both_m1", 6801)
        assert stamps == pytest.approx([6.2, 6.45, 6.7])
    else:
        await ctrl.action("set_mode_both_m1")
        assert stamps == pytest.approx([6.2, 6.45, 6.7, 6.95, 7.2, 7.45])
    assert written(coordinator) == [b"AT+SETMODE=BOTH M1\r\n"] * len(stamps)
