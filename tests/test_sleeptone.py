"""End-to-end controls and literal vectors from Sleeptone 1.0.3 (4)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import voluptuous as vol

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.sleeptone import SleeptoneController
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_SLEEPTONE,
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
)
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import sleeptone as app
from scripts import wire_inputs, wire_snapshot
from tests.form_helpers import NEW_BED_ROUTES, form_fields, marker_default, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_controller_contract import _create_controller_for_bed_type
from tests.test_detection import _make_service_info

VECTORS = json.loads((Path(__file__).parent / "fixtures/sleeptone.json").read_text())
NOW = datetime.fromisoformat("2026-12-15T06:45:30")
EFFECTS = {"memory-a": "memory_1", "memory-b": "memory_2", "massage": "massage"}
SCENARIOS = {"box15": "sleeptone", "box24": "sleeptone:box24"}


@pytest.mark.parametrize("route", VECTORS)
def test_all_literal_writes(route):
    actual = {key: app.control(route, key) for key in app.PROFILES[route].keys}
    actual.update(
        {
            "clock": app.clock(route, NOW),
            "query_alarm": app.ALARM_QUERIES[route],
            "alarm_disable": app.alarm(route, False, 6, 45, "memory_2"),
            "alarm_enable-alternate-time": app.alarm(route, True, 23, 0, "massage"),
            **{
                f"alarm_enable-{name}": app.alarm(route, True, 6, 45, effect)
                for name, effect in EFFECTS.items()
            },
        }
    )
    if route == "box24":
        actual["query_massage"] = app.MASSAGE_QUERY
    assert {key: data.hex() for key, data in actual.items()} == VECTORS[route]["frames"]


@pytest.mark.parametrize("entry", NEW_BED_ROUTES)
@pytest.mark.parametrize(("name", "route"), [("Smartbed-445", "box24"), ("SmartBed-445", "box15")])
async def test_pick_and_confirm_route(hass, entry, name, route):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await flow.async_step_select_app()
    choice = form["data_schema"].schema[CONF_BED_TYPE].rows()["Sleeptone app (S5000)"]
    assert choice == BED_TYPE_SLEEPTONE
    flow._discovery_info = _make_service_info(name="Smartbed advertisement")
    flow._discovery_info.device.name = name
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, entry, choice)
    assert form["step_id"] == "profile_questions"
    field = next(m for m in form_fields(form["data_schema"]) if m.schema == CONF_PROTOCOL_VARIANT)
    assert marker_default(field) == (vol.UNDEFINED if entry == "typed" else route)
    result = await flow.async_step_profile_questions({CONF_PROTOCOL_VARIANT: route})
    assert result["step_id"] == "finish_settings"
    assert flow._manual_data[CONF_PROTOCOL_VARIANT] == route
    assert flow._manual_data["has_light"] is True


def test_shared_name_is_only_a_candidate():
    assert app.route_for_name(None) is None
    assert app.route_for_name("") is None
    advertisement = _make_service_info(name="Smartbed 01")
    advertisement.device.name = "Desk"
    result = detect_bed_type_detailed(advertisement)
    assert BED_TYPE_SLEEPTONE not in {result.bed_type, *(result.ambiguous_types or ())}
    for name, expected in (("Smartbed 01", True), ("Desk", False)):
        result = detect_bed_type_detailed(_make_service_info(name=name))
        assert (
            BED_TYPE_SLEEPTONE in {result.bed_type, *(result.ambiguous_types or ())}
        ) is expected
        assert result.bed_type != BED_TYPE_SLEEPTONE or result.confidence < 0.5


@pytest.mark.parametrize(
    ("name", "transport", "candidate"),
    [
        ("Test Device", "box15", True),
        ("Test Device", "box24", False),
        ("Smartbed S5", "box24", True),
        ("STAR252201123456", "box15", False),
    ],
)
def test_shared_services_preserve_specific_bed_matches(name, transport, candidate):
    info = _make_service_info(name=name, service_uuids=[app.TRANSPORTS[transport].write_service])
    result = detect_bed_type_detailed(info)
    assert (BED_TYPE_SLEEPTONE in (result.ambiguous_types or ())) is candidate


async def connected(route):
    controller = await _create_controller_for_bed_type(BED_TYPE_SLEEPTONE, route)
    assert isinstance(controller, SleeptoneController)
    coord = controller._coordinator
    coord.motor_count = 3
    coord.motor_pulse_count = 3
    coord.cancel_command = asyncio.Event()
    coord.record_command_trace = MagicMock()
    coord.handle_raw_notification = MagicMock()
    state = {}

    def publish(*updates):
        state.update((str(u.key), u.value) for u in updates)

    coord.handle_controller_state_updates = publish
    client = MagicMock(is_connected=True)
    client.services = wire_snapshot.FakeServices(wire_inputs.case(SCENARIOS[route])[1])
    client.start_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()
    coord.client = client
    await controller.async_discover_capabilities()
    await controller.start_notify()
    await controller.start_notify()
    client.start_notify.assert_awaited_once()
    assert client.start_notify.call_args.args[0].uuid == VECTORS[route]["notify"]
    client.write_gatt_char.assert_not_called()
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs", "neck"]
    assert not controller.supports_memory_presets
    return controller, client, state


@pytest.mark.parametrize("route", VECTORS)
async def test_notifications_drive_sensors(route):
    for case in VECTORS[route]["reports"].values():
        controller, client, state = await connected(route)
        char, receive = client.start_notify.call_args.args
        if case.get("saved"):
            receive(char, bytearray.fromhex(case["saved"]))
            assert not state
        receive(char, bytearray.fromhex(case["input"]))
        expected = case.get("expected")
        if expected is None:
            assert not state
        elif "timer" in expected:
            timer = controller.controller_state_sensor_specs[0]
            assert state[timer.state_key] == {1: 10, 2: 20, 3: 30}.get(expected["timer"])
            assert [state[k] for k in timer.attribute_keys] == [
                expected[k] for k in ("head", "foot", "wave")
            ]
        else:
            alarm = controller.controller_state_binary_sensor_specs[0]
            assert state[alarm.state_key] is expected["enabled"]
            assert [state[k] for k in alarm.attribute_keys] == [
                f"{expected['hour']:02d}:{expected['minute']:02d}",
                {17: "memory_1", 19: "memory_2", 9: "massage"}.get(expected["mode"]),
            ]
        controller.on_disconnect()
        state.clear()
        receive(char, bytearray.fromhex(case["input"]))
        assert not state


@pytest.mark.parametrize("route", VECTORS)
async def test_gatt_must_support_response_and_use_the_selected_service(route):
    controller, client, _ = await connected(route)
    writer = client.services.get_characteristic(VECTORS[route]["write"])
    writer.properties = ["write-without-response"]
    with pytest.raises(BedNotConnectedError):
        await controller.async_discover_capabilities()
    client.services = wire_snapshot.FakeServices(wire_inputs.case(SCENARIOS[route])[1])
    client.services.get_service(app.TRANSPORTS[route].notify_service).uuid = "wrong"
    with pytest.raises(BedNotConnectedError):
        await controller.async_discover_capabilities()
    client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("route", VECTORS)
async def test_press_and_release_timeline(route):
    controller, client, _ = await connected(route)
    vectors = VECTORS[route]
    frame = {key: bytes.fromhex(data) for key, data in vectors["frames"].items()}
    stop = frame["stop"]
    with virtual_clock() as clock:
        writes = []

        async def send(char, data, *, response):
            assert char.uuid == vectors["write"] and response is True
            writes.append((round((clock.now - start) * 1000), data))

        client.write_gatt_char.side_effect = send
        for key in controller.held_control_options:
            start = clock.now
            writes.clear()
            await controller.hold_control(key, 530)
            ticks = [0, 200, 400] if key in (*app.PRESETS, "light_toggle") else [200, 400]
            expected = [*((ms, frame[key]) for ms in ticks), (730, stop)]
            if route == "box24" and key in app.MASSAGE:
                expected.extend([(730, frame["query_massage"]), (930, frame["query_massage"])])
            assert writes == expected, key
        for key in ("back_up", "neck_down", "legs_down"):
            start = clock.now
            writes.clear()
            await controller.hold_control(key, 85)
            assert writes == [(285, stop)]
        writes.clear()
        start = clock.now
        await controller.stop_all()
        assert writes == [(200, stop)]


@pytest.mark.parametrize("route", VECTORS)
async def test_alarm_controls_refresh_and_clock(monkeypatch, route):
    controller, client, _ = await connected(route)
    frames = VECTORS[route]["frames"]
    with virtual_clock() as clock:
        writes = []

        async def send(char, data, *, response):
            assert response
            writes.append((round((clock.now - start) * 1000), data.hex()))

        client.write_gatt_char.side_effect = send
        for label, effect in [*EFFECTS.items(), ("disable", "none")]:
            writes.clear()
            start = clock.now
            await controller.configure_alarm(
                AlarmRequest(
                    enabled=effect != "none",
                    hour=6,
                    minute=45,
                    wake_action=effect,
                    reference_time=NOW,
                )
            )
            key = "alarm_disable" if effect == "none" else f"alarm_enable-{label}"
            expected = [(200, frames[key])]
            if route == "box24":
                expected.extend([(600, frames["query_alarm"]), (800, frames["query_alarm"])])
            assert writes == expected
        monkeypatch.setattr("homeassistant.util.dt.now", lambda: NOW)
        writes.clear()
        start = clock.now
        await controller.sync_clock()
        assert writes == [(200, frames["clock"])]
        refreshes = {
            spec.key: spec for spec in controller.controller_button_specs if spec.diagnostic
        }
        assert ("sleeptone_query_massage" in refreshes) == (route == "box24")
        for key, button in refreshes.items():
            writes.clear()
            start = clock.now
            await button.press_fn(controller)
            assert writes == [(ms, frames[key.removeprefix("sleeptone_")]) for ms in (0, 200, 200)]


@pytest.mark.parametrize("route", VECTORS)
async def test_link_loss_retires_the_periodic_writer(route):
    controller, client, _ = await connected(route)
    replacement = MagicMock(is_connected=True, services=client.services)
    replacement.write_gatt_char = AsyncMock()

    async def reconnect(*args, **kwargs):
        controller.on_disconnect()
        controller._coordinator.client = replacement
        await controller.async_discover_capabilities()

    client.write_gatt_char.side_effect = reconnect
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await controller.hold_control("back_up", 630)
    client.write_gatt_char.assert_awaited_once()
    replacement.write_gatt_char.assert_not_called()


def _entry(route):
    return {
        "address": "11:22:33:44:55:66",
        "name": "Sleeptone",
        CONF_BED_TYPE: BED_TYPE_SLEEPTONE,
        CONF_PROTOCOL_VARIANT: route,
        **wire_inputs.case(SCENARIOS[route])[0].entry_data,
    }


def _probe_flow(hass, monkeypatch, route, reconfigure, receiver="matching"):
    from custom_components.adjustable_bed import config_flow

    previous = "box15" if route == "box24" else "box24"
    offered = previous if receiver == "other" else route
    table = wire_snapshot.FakeServices(
        {"pool": []} if receiver == "empty" else wire_inputs.case(SCENARIOS[offered])[1]
    )
    if receiver != "empty":
        table.get_characteristic(VECTORS[offered]["notify"]).properties = ["indicate"]
    client = MagicMock(is_connected=True, services=table)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    entry = None
    if reconfigure:
        from pytest_homeassistant.common import MockConfigEntry

        from custom_components.adjustable_bed.const import DOMAIN
        from custom_components.adjustable_bed.profile_migration import reconfigure_context

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleeptone",
            data=_entry(previous),
            unique_id=_entry(previous)["address"],
        )
        entry.add_to_hass(hass)
        flow.context = reconfigure_context(entry)
        assert flow._stage_reconfigure(entry) is None
    monkeypatch.setattr(flow, "_verification_possible", lambda: receiver != "no_scanner")
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    if receiver == "interrupted":
        monkeypatch.setattr(
            config_flow, "discover_services", AsyncMock(side_effect=ConnectionError)
        )
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock())
    return flow, entry, connect


async def _probe_result(flow, progress):
    task = progress["progress_task"]
    assert task is not None
    await task
    if progress["step_id"] == "migration_check":
        await flow.async_step_migration_check()
    else:
        await flow.async_step_setup_progress()
    return await flow.async_step_verify_connection()


@pytest.mark.parametrize("route", VECTORS)
@pytest.mark.parametrize("raises", [False, True])
@pytest.mark.parametrize("reconfigure", [False, True])
async def test_probe_must_release_the_link_before_setup(
    hass, monkeypatch, route, raises, reconfigure
):
    from custom_components.adjustable_bed.address_lock import async_get_connect_lock
    from tests.test_config_flow import _patch_gate

    flow, entry, connect = _probe_flow(hass, monkeypatch, route, reconfigure)
    client = connect.return_value
    client.disconnect.side_effect = ConnectionError("disconnect failed") if raises else None
    lock = async_get_connect_lock(hass, _entry(route)["address"])
    retry = (
        flow.async_step_migration_check_failed if reconfigure else flow.async_step_verify_connection
    )
    with _patch_gate("hci0", -55):
        progress = await flow._finish_with_verify(_entry(route), "Sleeptone")
        verify = await _probe_result(flow, progress)
        assert flow.operation.result.payload.sleeptone_gatt_valid is None
        if entry is None:
            assert (await flow.async_step_verify_connection({"action": "finish"}))[
                "step_id"
            ] == "verify_connection"
        for result in (verify, await _probe_result(flow, await retry({"action": "retry"}))):
            assert result["step_id"] == (
                "migration_check_failed" if reconfigure else "verify_connection"
            )
            detail = result["description_placeholders"]["detail" if reconfigure else "capabilities"]
            assert "could not close the Bluetooth connection" in detail
        assert lock.retained_setup_client is client
        connect.assert_awaited_once()
        if entry is not None:
            assert entry.data[CONF_PROTOCOL_VARIANT] != route

        # A backend can also raise after the link has already closed.
        replacement = MagicMock(is_connected=True, services=client.services)

        def close_then_raise():
            replacement.is_connected = False
            raise ConnectionError("already closed")

        replacement.disconnect = AsyncMock(side_effect=close_then_raise)
        connect.return_value = replacement
        client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
        await _probe_result(flow, await retry({"action": "retry"}))
    assert not client.is_connected and lock.retained_setup_client is None
    assert connect.await_count == 2
    assert flow.operation.result.succeeded
    assert not replacement.is_connected


async def test_fresh_offline_setup_respects_previous_flows_link(hass, monkeypatch):
    from custom_components.adjustable_bed.address_lock import async_get_connect_lock

    route = "box15"
    data = _entry(route)
    previous = MagicMock(is_connected=True)
    previous.disconnect = AsyncMock()
    lock = async_get_connect_lock(hass, data["address"])
    lock.retain_setup_client(previous)
    for live in (True, False):
        previous.is_connected = live
        flow, _, connect = _probe_flow(hass, monkeypatch, route, False, "no_scanner")
        result = await flow._finish_with_verify(data.copy(), "Sleeptone")
        assert result["type"] == ("abort" if live else "create_entry")
        if live:
            assert result["reason"] == "setup_connection_still_connected"
        connect.assert_not_awaited()
        previous.disconnect.assert_not_awaited()


@pytest.mark.parametrize("change_app", [False, True])
@pytest.mark.parametrize("releases", [False, True])
async def test_lost_scanner_does_not_bypass_probe_release(hass, monkeypatch, change_app, releases):
    from custom_components.adjustable_bed.address_lock import async_get_connect_lock
    from tests.test_config_flow import _patch_gate

    route = "box15"
    flow, _, connect = _probe_flow(hass, monkeypatch, route, False)
    client = connect.return_value
    client.disconnect.side_effect = None
    lock = async_get_connect_lock(hass, _entry(route)["address"])
    with _patch_gate("hci0", -55):
        await _probe_result(flow, await flow._finish_with_verify(_entry(route), "Sleeptone"))
        assert lock.retained_setup_client is client
        monkeypatch.setattr(flow, "_verification_possible", lambda: False)
        if releases:
            client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
        if change_app:
            choice = await flow.async_step_verify_connection({"action": "change_app"})
            assert choice["step_id"] == "select_app"
            result = await flow.async_step_select_app({CONF_BED_TYPE: BED_TYPE_SLEEPTONE})
            assert result["step_id"] == ("profile_questions" if releases else "select_app")
            if not releases:
                assert result["errors"] == {"base": "svenson_probe_release"}
        else:
            result = await flow._finish_with_verify(_entry(route), "Sleeptone")
            assert result["type"] == ("create_entry" if releases else "abort")
            if not releases:
                assert result["reason"] == "setup_connection_still_connected"
        assert lock.retained_setup_client is (None if releases else client)
        connect.assert_awaited_once()


@pytest.mark.parametrize("route", VECTORS)
@pytest.mark.parametrize("receiver", ["matching", "other", "empty", "interrupted", "no_scanner"])
@pytest.mark.parametrize("reconfigure", [False, True])
async def test_setup_rejects_the_other_transport_without_writing(
    hass, monkeypatch, route, receiver, reconfigure
):
    from homeassistant.data_entry_flow import FlowResultType

    from tests.test_config_flow import _patch_gate

    flow, entry, connect = _probe_flow(hass, monkeypatch, route, reconfigure, receiver)
    client = connect.return_value
    previous = "box15" if route == "box24" else "box24"
    with _patch_gate("hci0", -55):
        progress = await flow._finish_with_verify(_entry(route), "Sleeptone")
        if receiver == "no_scanner":
            connect.assert_not_awaited()
            if entry is None:
                assert progress["type"] is FlowResultType.CREATE_ENTRY
            else:
                assert progress["step_id"] == "migration_confirm"
                assert entry.data[CONF_PROTOCOL_VARIANT] == previous
            return
        assert progress.get("step_id") == ("migration_check" if reconfigure else "setup_progress")
        verify = await _probe_result(flow, progress)
    if entry is not None:
        if receiver == "matching":
            assert verify["step_id"] == "migration_confirm"
        else:
            assert verify["step_id"] == "migration_check_failed"
            assert "Sleeptone" in verify["description_placeholders"]["detail"]
        assert entry.data[CONF_PROTOCOL_VARIANT] == previous
    elif receiver == "interrupted":
        assert verify["step_id"] == "verify_connection"
        assert (await flow.async_step_verify_connection({"action": "finish"}))[
            "step_id"
        ] == "verify_connection"
    elif receiver == "matching":
        result = await flow.async_step_verify_connection({})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_PROTOCOL_VARIANT] == route
    else:
        result = await flow.async_step_verify_connection({})
        assert "Sleeptone" in verify["description_placeholders"]["capabilities"]
        assert result["step_id"] == "profile_questions"
        assert result["errors"] == {CONF_PROTOCOL_VARIANT: "sleeptone_gatt"}
    client.write_gatt_char.assert_not_called()
    client.start_notify.assert_not_called()


@pytest.mark.parametrize("route", VECTORS)
async def test_delayed_alarm_rechecks_the_selected_target_at_submission(route):
    from custom_components.adjustable_bed.alarm import ALARM_WRITE_ADMISSION

    controller, client, _ = await connected(route)

    def changed():
        raise RuntimeError("target changed")

    with (
        virtual_clock(),
        ALARM_WRITE_ADMISSION.set(changed),
        pytest.raises(RuntimeError, match="target changed"),
    ):
        await controller.configure_alarm(
            AlarmRequest(enabled=True, hour=6, minute=45, wake_action="massage", reference_time=NOW)
        )
    client.write_gatt_char.assert_not_called()


async def service_coordinator(hass, monkeypatch, route):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.const import DOMAIN
    from custom_components.adjustable_bed.controller_factory import create_controller
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    data = {**_entry(route), "connection_mode": "always"}
    entry = MockConfigEntry(domain=DOMAIN, title="Bed", data=data)
    coord = AdjustableBedCoordinator(hass, entry)
    client = coord._client = MagicMock(is_connected=True, address=data["address"])
    client.services = wire_snapshot.FakeServices(wire_inputs.case(SCENARIOS[route])[1])
    client.start_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()
    controller = await create_controller(coord, BED_TYPE_SLEEPTONE, route, client)
    coord._controller = controller
    monkeypatch.setattr(coord, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(coord, "_async_refresh_controller_auth", AsyncMock())
    await controller.async_discover_capabilities()
    await controller.start_notify()
    return coord, client


@pytest.mark.parametrize("route", VECTORS)
async def test_received_values_are_visible_on_the_dashboard(hass, monkeypatch, route):
    from custom_components.adjustable_bed.binary_sensor import _binary_sensor_entities_for
    from custom_components.adjustable_bed.sensor import _sensor_entities_for

    coord, client = await service_coordinator(hass, monkeypatch, route)
    status = next(
        sensor
        for sensor in _sensor_entities_for(hass, coord)
        if sensor.translation_key == "massage_timer"
    )
    alarm = next(
        sensor
        for sensor in _binary_sensor_entities_for(hass, coord)
        if sensor.translation_key == "sleeptone_alarm"
    )
    char, receive = client.start_notify.await_args.args
    reports = VECTORS[route]["reports"]
    for key in ("massage-23", "alarm") if route == "box15" else ("massage", "alarm-memory-a"):
        receive(char, bytearray.fromhex(reports[key]["input"]))
    assert status.native_value == (20 if route == "box15" else 30)
    assert status.extra_state_attributes["massage_wave"] == (3 if route == "box15" else 2)
    assert alarm.is_on is True
    assert alarm.extra_state_attributes["alarm_time"] == "06:45"
    assert alarm.extra_state_attributes["alarm_wake_action"] == "memory_1"


@pytest.mark.parametrize("route", VECTORS)
async def test_alarm_service_and_short_timed_move(hass, monkeypatch, route):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed import services
    from custom_components.adjustable_bed.const import DOMAIN

    coord, client = await service_coordinator(hass, monkeypatch, route)
    await services.async_register_services(hass)
    monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_: ([(coord, "both")], []))
    frames = VECTORS[route]["frames"]

    async def invoke(action, **fields):
        await hass.services.async_call(
            DOMAIN, action, {"device_id": "bed", **fields}, blocking=True
        )

    with virtual_clock():
        with pytest.raises(ServiceValidationError):
            await invoke("set_alarm", enabled=True, time="06:45:00", wake_action="memory_1")
        with pytest.raises(ServiceValidationError):
            await invoke("set_alarm", enabled=True, time="06:45:00")
        client.write_gatt_char.assert_not_called()
        for name, effect in EFFECTS.items():
            await invoke(
                "set_alarm",
                enabled=True,
                time="06:45:00",
                wake_action=effect,
                **({"confirm_custom_position": True} if effect != "massage" else {}),
            )
            expected = [frames[f"alarm_enable-{name}"]]
            if route == "box24":
                expected += [frames["query_alarm"]] * 2
            assert [
                call.args[1].hex() for call in client.write_gatt_char.await_args_list
            ] == expected
            client.write_gatt_char.reset_mock()
        await invoke("timed_move", motor="neck", direction="down", duration_ms=100)
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            frames["stop"]
        ]


@pytest.mark.parametrize(("delay", "release_ms"), [(0.15, 730), (0.45, 850)])
async def test_slow_response_does_not_shift_the_release_deadline(delay, release_ms):
    controller, client, _ = await connected("box15")
    frames = VECTORS["box15"]["frames"]
    writes = []
    with virtual_clock() as clock:

        async def write(_handle, data, *, response):
            writes.append((round(clock.now * 1000), data.hex()))
            if len(writes) == 2:
                await asyncio.sleep(delay)

        client.write_gatt_char.side_effect = write
        await controller.hold_control("back_up", 530)
    assert writes == [
        (200, frames["back_up"]),
        (400, frames["back_up"]),
        (release_ms, frames["stop"]),
    ]


@pytest.mark.parametrize(
    ("ending", "query_times"),
    [
        ("release", [730, 930]),
        ("pointer_cancel", [730, 930]),
        ("expire", [730, 930]),
        ("replace", [730]),
        ("stop", []),
    ],
)
async def test_box24_massage_lease_refreshes_only_until_the_next_command(
    hass, monkeypatch, ending, query_times
):
    from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
    from tests.test_vmatbasic_public import close

    coord, client = await service_coordinator(hass, monkeypatch, "box24")
    frames = VECTORS["box24"]["frames"]
    writes = []
    lease = HoldLease(
        owner="dashboard",
        generation=1,
        action="massage_head",
        duration_s=0.53 if ending == "expire" else 2,
    )
    try:
        with virtual_clock() as clock:

            async def write(_handle, data, *, response):
                writes.append((round(clock.now * 1000), data.hex()))
                if len(writes) == 2:
                    await asyncio.sleep(0.15)

            client.write_gatt_char.side_effect = write
            coord.claim_hold_lease(lease)
            held = asyncio.create_task(
                coord.async_execute_controller_command(
                    lambda ctrl: ctrl.hold_control("massage_head", 30000),
                    kind=CommandKind.HOLD,
                    lease=lease,
                )
            )
            if ending == "stop":
                await asyncio.sleep(0.53)
                await coord.async_stop_command()
            elif ending != "expire":
                await asyncio.sleep(0.53)
                release = asyncio.create_task(
                    coord.async_release_hold(
                        lease.owner, lease.generation, cancelled=ending == "pointer_cancel"
                    )
                )
                if ending == "replace":
                    await asyncio.sleep(0.3)
                    await coord.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
                await release
            await held
    finally:
        await close(coord)
    assert writes[:3] == [
        (200, frames["massage_head"]),
        (400, frames["massage_head"]),
        (730, frames["stop"]),
    ]
    assert [ms for ms, payload in writes if payload == frames["query_massage"]] == query_times
