"""Softide frozen contracts through codec, session, native HA and command lanes."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.sleep_assistant import softide as bed
from custom_components.adjustable_bed.beds.sleep_assistant.softide_state import (
    Rates,
    SoftideState,
    no_data,
)
from custom_components.adjustable_bed.codec import richmat
from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.profiles import myside as myside_app
from custom_components.adjustable_bed.profiles import softide as app
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_lattoflex import bluez_transport as bluez_transport
from tests.test_lattoflex import receiver as lattoflex_receiver
from tests.test_lattoflex import selection as lattoflex_selection

FIXTURES = Path(__file__).parent / "fixtures/softide"
VECTORS = json.loads((FIXTURES / "vectors.json").read_text())
COMMANDS = json.loads((FIXTURES / "commands.json").read_text())
CURRENT_VECTORS = json.loads((FIXTURES / "vectors_126.json").read_text())
ADDRESS = "AA:BB:CC:DD:01:82"
NAME = "KSWF16S182"


def data(model="3", route="primary", sensors="single", prepare=False):
    return {
        "address": ADDRESS,
        "name": NAME,
        const.CONF_BLE_DEVICE_NAME: NAME,
        const.CONF_BED_TYPE: "softide",
        const.CONF_PROTOCOL_VARIANT: model,
        const.CONF_PRODUCT_TYPE: route,
        app.CONF_SENSORS: sensors,
        app.CONF_PREPARE: prepare,
        const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_HAS_MASSAGE: False,
        const.CONF_MOTOR_COUNT: 3 if model in ("4", "9") else 2,
        const.CONF_MOTOR_PULSE_COUNT: 1,
        const.CONF_MOTOR_PULSE_DELAY_MS: 300,
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
    }


def entry(hass, model="3", route="primary", sensors="single", prepare=False, *, address=ADDRESS):
    e = MockConfigEntry(
        domain=const.DOMAIN,
        title="Softide",
        unique_id=address,
        version=5,
        minor_version=3,
        data={**data(model, route, sensors, prepare), "address": address},
    )
    e.add_to_hass(hass)
    return e


def gatt(properties=("write",)):
    return _tool().FakeServices(
        {
            "services": {app.SERVICE: [app.WRITE, app.NOTIFY]},
            "properties": {app.WRITE: list(properties), app.NOTIFY: ["notify"]},
        }
    )


async def connected(hass, client, model="3", route="primary", sensors="single", prepare=False):
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    e = entry(hass, model, route, sensors, prepare)
    c = AdjustableBedCoordinator(hass, e)
    client.services = gatt()
    c._client = client
    c._controller = controller = bed.SoftideController(c, app.selected(e.data))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    return c, controller


def written(client):
    return [c.args[1] for c in client.write_gatt_char.await_args_list]


def automatic_rest_frames():
    frames = [frame for _, frame in app.program("rest")]
    frames.insert(1, app.frame("disable_uploads"))
    return frames


@pytest.mark.parametrize(
    "row",
    [v for v in VECTORS if not v["fixture_disposition"].startswith(("DEAD", "DEFERRED"))],
    ids=lambda r: r["id"],
)
def test_all_frozen_reachable_literals_use_production_codec(row):
    inputs = row["inputs"]
    expected = bytes.fromhex(row["expected_bytes"])
    if "key" in inputs:
        assert app.instruction(inputs["key"]) == expected
    else:
        candidates = [
            *codec.SOFTIDE_LITERALS.values(),
            *(codec.aa_key(v[1]) for v in app.PROGRAMS.values()),
            *(app.frame(k) for k in app.WORDS),
        ]
        assert expected in candidates


def test_all_49_command_rows_have_identical_production_wire():
    for row in COMMANDS:
        if "key" in row:
            assert app.instruction(row["key"]) == bytes.fromhex(row["bytes"]), row["id"]
        elif row["kind"] == "program":
            action = next(
                key
                for key, (name, _) in app.PROGRAMS.items()
                if name.casefold() == row["action"].split(" / ")[0].casefold()
            )
            records = app.program(action)
            assert [at for at, _ in records] == [0, 200, 200, 800, 800, 1400, 1400]
            assert records[-2][1] == bytes.fromhex(row["target_frame"])
        elif row["event_id"] == 1061:
            assert row["bytes"].startswith("NO FRAME")
        else:
            assert bytes.fromhex(row["bytes"]) in [
                app.frame("stop"),
                *codec.SOFTIDE_LITERALS.values(),
            ]
    for row in json.loads((FIXTURES / "literals.json").read_text()):
        if row["scope"] == "DIRECT_BLE" and row["disposition"] not in ("DEAD/UNUSED",):
            candidates = {
                *codec.SOFTIDE_LITERALS.values(),
                *(codec.aa_key(v[1]) for v in app.PROGRAMS.values()),
                *(app.frame(k) for k in app.WORDS),
            }
            assert bytes.fromhex(row["hex"]) in candidates
    assert app.instruction(3) == app.frame("stop")
    assert app.instruction(5) == bytes.fromhex("AA03000A00040105000000F5F355")
    assert app.instruction(10) == bytes.fromhex("AA03000A0004010A000000F0F355")


# The care-release rows remain in the fixture. The native hold matrix checks
# that those releases add no write to the transmitted movement frames.
@pytest.mark.parametrize(
    "row", [row for row in CURRENT_VECTORS if row[1] != "care_release"], ids=lambda row: row[0]
)
def test_126_vectors_reuse_the_same_codec(row):
    _, action, value = row
    if action == "instruction":
        key, expected = value
        assert app.instruction(key) == bytes.fromhex(expected)
    elif isinstance(value, list):
        assert app.program(action) == tuple((at, bytes.fromhex(frame)) for at, frame in value)
    else:
        assert app.frame(action) == bytes.fromhex(value)


@pytest.mark.parametrize(
    "model,layout",
    [
        ("1", "S100"),
        ("2", "S100"),
        ("3", "S300"),
        ("4", "S300Y"),
        ("5", "S100"),
        ("6", "S100"),
        ("7", "S100"),
        ("8", "S300"),
        ("9", "S300Y"),
        ("10", "S300"),
        ("11", "S300"),
        ("other", "S100"),
        ("-1", None),
    ],
)
def test_local_selector_gates(model, layout):
    p = app.selected(data(model))
    assert p.layout == layout
    assert replace(p, route="care").layout == (layout or "S100")
    assert bool(p.axes) == (layout is not None)
    assert ("relaxation" in p.controls) == (layout in ("S300", "S300Y"))
    assert ("after_drinking" in p.programs) == (model in ("-1", "3", "4", "8", "9", "other"))
    assert not replace(p, route="care").programs


@pytest.mark.parametrize("model", app.MODELS)
@pytest.mark.parametrize("route", app.ROUTES)
async def test_real_setup_factory_and_profile_id(hass, model, route):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.detection import BED_TYPE_DISPLAY_NAMES
    from custom_components.adjustable_bed.profile_id import resolve_profile_id
    from tests.form_helpers import finish_new_bed

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: BED_TYPE_DISPLAY_NAMES["softide"]})
    result = await flow.async_step_manual_entry({"address": ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions(
        {
            const.CONF_PROTOCOL_VARIANT: model,
            const.CONF_PRODUCT_TYPE: route,
            app.CONF_SENSORS: "combined",
            const.CONF_BLE_DEVICE_NAME: NAME,
            app.CONF_PREPARE: False,
        }
    )
    await finish_new_bed(flow, result)
    saved = flow._finish_with_verify.await_args.args[0]
    assert app.selected(saved) == app.SoftideProfile(model, route, "combined", NAME)
    from custom_components.adjustable_bed.bed_traits import reads_positions

    assert not reads_positions(saved)
    assert saved[const.CONF_MOTOR_PULSE_DELAY_MS] == 300
    assert not saved[const.CONF_HAS_MASSAGE]  # App-declared shapes, no generic duplicates.
    assert resolve_profile_id(saved) == f"softide:{model}"


@pytest.mark.parametrize(
    "name,services", [(NAME, []), ("prefix" + NAME, []), ("Unknown", [app.SERVICE])]
)
def test_shared_discovery_is_only_a_low_confidence_candidate(name, services):
    from custom_components.adjustable_bed.detection import detect_bed_type_detailed
    from tests.test_detection import _make_service_info

    result = detect_bed_type_detailed(_make_service_info(name=name, service_uuids=services))
    assert "softide" in {result.bed_type, *(result.ambiguous_types or ())}
    if result.bed_type == "softide":
        assert result.confidence < 0.7


def test_discovery_respects_receiver_and_exclusion_precedence():
    from custom_components.adjustable_bed.detection import detect_bed_type_detailed
    from tests.test_detection import _make_service_info

    for name in ("keyboard", "mouse", "Thermometer"):
        result = detect_bed_type_detailed(
            _make_service_info(name=name, service_uuids=[app.SERVICE])
        )
        assert result.bed_type != "softide"
    result = detect_bed_type_detailed(
        _make_service_info(name=NAME, service_uuids=[const.LINAK_CONTROL_SERVICE_UUID])
    )
    assert result.bed_type == "linak"


@pytest.mark.parametrize("model", app.MODELS)
@pytest.mark.parametrize("route", app.ROUTES)
async def test_actual_entities_services_and_card_holds(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    model,
    route,
):
    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass, model, route)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    c = hass.data[const.DOMAIN][e.entry_id]
    controller = c.controller
    assert isinstance(controller, bed.SoftideController)
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    entities = [v for v in er.async_get(hass).entities.values() if v.config_entry_id == e.entry_id]
    assert len([e for e in entities if e.domain == "cover"]) == len(controller.profile.axes)
    assert controller.memory_slot_count == 0 and not controller.supports_memory_programming
    assert not any("memory" in v.unique_id or "light" in v.unique_id for v in entities)
    assert any(v.unique_id.endswith("_softide_bow") for v in entities) == (
        route == "primary" and model in ("-1", "3", "4", "8", "9", "other")
    )
    assert controller.execution.declared == {"hold"}
    device = next(v.device_id for v in entities if v.device_id)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    receive(sender, bytearray(packet(3, Ftype=0, FuncF=1, Tim=6000)))
    assert c.controller_state[MASSAGE_TIMER_MINUTES] == 2
    timer = next(v for v in entities if v.translation_key == "softide_timer")
    assert hass.states.get(timer.entity_id).state == "2"
    with virtual_clock():
        for action in controller.held_control_options:
            mock_bleak_client.write_gatt_char.reset_mock()
            await hass.services.async_call(
                const.DOMAIN,
                "hold_control",
                {"device_id": device, "control": action, "duration": 0.65},
                blocking=True,
            )
            frames = written(mock_bleak_client)
            expected = [app.frame(action)] * (3 if action.endswith(("_up", "_down")) else 1)
            if route == "primary":
                expected.append(app.frame("stop"))
            assert frames == expected, action
        for action in (*controller.profile.controls, *controller.profile.programs):
            if action in ("flat", "zero_g", "tv", "reading"):
                entity = next(e for e in entities if e.translation_key == f"preset_{action}")
            else:
                entity = next(e for e in entities if e.unique_id.endswith(f"_softide_{action}"))
            assert hass.states.get(entity.entity_id).attributes["card_section"] in (
                "massage",
                "massage_timer",
                "presets",
            )
            mock_bleak_client.write_gatt_char.reset_mock()
            await hass.services.async_call(
                "button", "press", {"entity_id": entity.entity_id}, blocking=True
            )
            if action in controller.profile.programs:
                expected = [frame for _, frame in app.program(action)]
                if action == "one_button_sleep":
                    expected.insert(0, app.frame("disable_uploads"))
            else:
                expected = [app.frame(action)]
                if route == "primary":
                    expected.append(app.frame("stop"))
                if (
                    action in ("massage_head", "massage_foot", "massage_timer")
                    or route == "primary"
                    and action in app.MODES
                ):
                    expected.append(app.frame("query"))
            assert written(mock_bleak_client) == expected, action
    await hass.config_entries.async_unload(e.entry_id)


@pytest.mark.parametrize("route", app.ROUTES)
async def test_refresh_timing_preparation_query_and_release(hass, mock_bleak_client, route):
    c, controller = await connected(hass, mock_bleak_client, route=route, prepare=True)
    times = []

    async def record(char, frame, **kwargs):
        times.append((round(asyncio.get_running_loop().time() * 1000), frame))

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_clock():
        await controller.hold_control("back_up", 650)
        start = times[0][0]
        assert [t - start for t, _ in times[:3]] == [0, 300, 600]
        if route == "primary":
            assert times[-1][0] - start == 650 and times[-1][1] == app.frame("stop")
        times.clear()
        await controller.perform("massage_head")
        start = times[0][0]
        assert times[0][1] == app.frame("prepare_frequency")
        assert next(t - start for t, f in times if f == app.frame("massage_head")) == 300
        assert times[-1][0] - start == 1000 and times[-1][1] == app.frame("query")
        times.clear()
        await controller.perform("massage_foot")
        assert app.frame("prepare_frequency") not in [f for _, f in times]


@pytest.mark.parametrize(
    "properties,response",
    [
        (("write",), True),
        (("write-without-response",), False),
        (("write", "write-without-response"), False),
    ],
)
async def test_exact_gatt_roles_and_write_mode(hass, mock_bleak_client, properties, response):
    c, controller = await connected(hass, mock_bleak_client)
    mock_bleak_client.services = gatt(properties)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    with virtual_clock():
        await controller.perform("reading")
    assert all(
        call.kwargs["response"] is response
        for call in mock_bleak_client.write_gatt_char.await_args_list
    )
    mock_bleak_client.services = gatt(())
    with pytest.raises(ConnectionError):
        await controller.async_discover_capabilities()
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ConnectionError):
        await controller.perform("reading")
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_inflight_cancellation_settles_original_write_before_cleanup(hass, mock_bleak_client):
    c, controller = await connected(hass, mock_bleak_client)
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def write(char, frame, **kwargs):
        if frame == app.frame("back_up"):
            entered.set()
            await proceed.wait()

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        task = asyncio.create_task(controller.hold_control("back_up", 500))
        await entered.wait()
        task.cancel()
        proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert written(mock_bleak_client) == [app.frame("back_up"), app.frame("stop")]


@pytest.mark.parametrize("route", app.ROUTES)
async def test_cancelled_program_has_no_late_stage(hass, mock_bleak_client, route):
    c, controller = await connected(hass, mock_bleak_client, route=route)
    if route == "care":
        with pytest.raises(ServiceValidationError):
            await controller.perform("one_button_sleep")
        return

    async def write(char, frame, **kwargs):
        if frame == app.frame("prepare_program"):
            c.cancel_command.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(asyncio.CancelledError):
        await controller.perform("one_button_sleep")
    assert written(mock_bleak_client) == [
        app.frame("disable_uploads"),
        app.frame("prepare_program"),
        app.frame("stop"),
    ]


async def test_queued_write_cancellation_and_session_replacement(hass, mock_bleak_client):
    c, controller = await connected(hass, mock_bleak_client)
    await controller._ble_lock.acquire()
    task = asyncio.create_task(controller.perform("reading"))
    await asyncio.sleep(0)
    c._position_connection_generation += 1
    controller._ble_lock.release()
    with pytest.raises(HomeAssistantError):
        await task
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    await controller.async_discover_capabilities()
    await controller.start_notify()
    await controller._ble_lock.acquire()
    task = asyncio.create_task(controller.perform("reading"))
    await asyncio.sleep(0)
    c.cancel_command.set()
    controller._ble_lock.release()
    with pytest.raises(asyncio.CancelledError):
        await task
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_write_and_notification_failures_do_not_publish_success(hass, mock_bleak_client):
    c, controller = await connected(hass, mock_bleak_client)
    mock_bleak_client.write_gatt_char.side_effect = BleakError("failed")
    with virtual_clock(), pytest.raises((BleakError, HomeAssistantError)):
        await controller.perform("one_button_sleep")
    assert c.controller_state.get(bed.PROGRAM) is None
    controller.on_disconnect()
    mock_bleak_client.start_notify.side_effect = BleakError("subscribe failed")
    await controller.async_discover_capabilities()
    with pytest.raises(BleakError):
        await controller.start_notify()
    assert controller._subscription is None
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ConnectionError):
        await controller.perform("reading")
    mock_bleak_client.write_gatt_char.assert_not_awaited()


def packet(code=1, device=NAME, **values):
    return json.dumps({"code": code, "data": values, "dvid": device, "ts": "1"}).encode()


def test_whole_callback_parser_exact_case_defaults_signed_chars_and_timer():
    d = codec.softide_notification(packet(hr=62, br=14, bm=1, lb=0, si=0, sn=7))
    assert d.data == codec.SoftideData(1, 14, 62, 0, 0, 7)
    assert codec.softide_notification(packet(HR=62)).data.hr == 0
    assert (
        codec.softide_notification(b'{"code":1,"data":{},"dvid":"\x80\xff"}').device
        == "\uff80\uffff"
    )
    for payload in (
        b"",
        b'{"code":1,"data":',
        b"null",
        b'{"code":1,"data":null}',
        packet(hr=True),
        packet(hr=2**31),
    ):
        assert codec.softide_notification(payload) is None
    for tim, expected in ((0, 1), (5999, 1), (6000, 2), (-6000, 0), (-5999, 1)):
        assert codec.SoftideFunction(Tim=tim, FuncF=1).timer_minutes == expected
    assert codec.SoftideFunction(Ftype=1, FuncF=1, Tim=6000).timer_minutes is None
    assert codec.SoftideFunction(FuncF=0, Tim=6000).timer_minutes == 0


def test_independent_sensor_consumers_and_no_data_boundary():
    d = codec.SoftideData(bm=1, hr=62, br=14)
    r = Rates()
    assert r.realtime(d, "single") == (62, 14) and r.twitch == 1
    for _ in range(99):
        r.realtime(d, "single")
    assert r.twitch == 1
    assert r.realtime(replace(d, lb=1), "single") == (0, 0) and r.twitch == 0
    m = Rates()
    assert m.moon(d, "combined", 2) == (62, 14)
    assert m.moon(replace(d, si=1, hr=70, br=12), "combined", 4) is None
    assert m.moon(d, "combined", 6) == (70, 14)
    assert m.moon(replace(d, lb=1), "combined", 8) == (70, 12)
    assert m.moon(d, "right", 9.5) is None
    assert m.moon(d, "right", 11) is None
    assert m.moon(d, "right", 12.501) == (62, 14)
    assert Rates().moon(replace(d, si=2), "left", 2) == (62, 14)
    a = Rates()
    assert a.relax(d, "combined", playing=True) is None
    assert a.relax(replace(d, si=1, hr=70, br=12), "combined", playing=True) == (70, 14)
    assert a.relax(replace(d, si=2), "left", playing=True) is None
    assert a.relax(d, "single", playing=False) is None
    assert a.relax(replace(d, lb=1), "single", playing=True) is None
    assert not no_data(18, 18) and no_data(20, 8) and not no_data(20, 7)
    state = SoftideState()
    state.start("one_button_sleep", 0)
    for i in range(20):
        assert not state.feed(replace(d, hr=0, br=0), "single", i * 2 + 2)
    assert state.moon.shown == 0
    result = False
    for i in range(19):
        result = state.feed(replace(d, hr=0, br=0), "single", 482 + i * 2)
    assert result and state.moon.shown == 19


async def test_readback_is_fenced_and_unknown_fields_stay_diagnostics(hass, mock_bleak_client):
    c, controller = await connected(hass, mock_bleak_client)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    receive(sender, bytearray(packet(hr=62, br=14, bm=1, lb=0, sn=55)))
    assert c.controller_state[bed.HEART] == 62 and c.controller_state[bed.TWITCH] == 1
    receive(sender, bytearray(packet(3, FuncF=1, Tim=6000, Tmasg=99, fmasg=8, hmasg=7)))
    assert c.controller_state[MASSAGE_TIMER_MINUTES] == 2
    raw = controller.protocol_diagnostics["last_record"]
    assert isinstance(raw, dict) and raw["data"]["hmasg"] == 7
    receive(sender, bytearray(packet(3, device="another", FuncF=1, Tim=18000)))
    assert c.controller_state[MASSAGE_TIMER_MINUTES] == 4
    controller.on_disconnect()
    receive(sender, bytearray(packet(hr=88)))
    assert c.controller_state[bed.HEART] is None
    assert not controller.supports_position_feedback


def test_recommendations_keep_explicit_app_and_strong_receivers():
    from custom_components.adjustable_bed.profile_recommendations import recommend_profile
    from tests.test_detection import _make_service_info

    assert (
        recommend_profile(data(), _make_service_info(name=NAME, service_uuids=[app.SERVICE]), {})
        is None
    )
    assert (
        recommend_profile(
            {const.CONF_BED_TYPE: "linak"},
            _make_service_info(name=NAME, service_uuids=[const.LINAK_CONTROL_SERVICE_UUID]),
            {},
        )
        is None
    )


@pytest.mark.parametrize("route", app.ROUTES)
async def test_native_scheduler_stop_cancels_pending_refresh_without_reconnecting(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, route
):
    mock_bleak_client.services = gatt()
    e = entry(hass, route=route)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    first = asyncio.Event()

    async def record(char, frame, **kwargs):
        if frame == app.frame("back_up"):
            first.set()

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_clock():
        task = asyncio.create_task(
            c.async_execute_controller_command(lambda ctrl: ctrl.hold_control("back_up", 10000))
        )
        await first.wait()
        await c.async_stop_command()
        await task
        await asyncio.sleep(2)
    frames = written(mock_bleak_client)
    assert frames[0] == app.frame("back_up")
    assert (
        all(f == app.frame("stop") for f in frames[1:]) if route == "primary" else len(frames) == 1
    )
    await hass.config_entries.async_unload(e.entry_id)


@pytest.mark.parametrize("interruption", ("unsubscribed", "session", "stop"))
async def test_batch_hold_checks_every_softide_before_first_write(
    hass,
    mock_bleak_client,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    interruption,
):
    second_address = "AA:BB:CC:DD:01:83"
    mock_bleak_client.services = gatt()
    other_client = MagicMock(spec=BleakClient, is_connected=True, services=gatt())

    async def disconnect_other():
        other_client.is_connected = False

    other_client.disconnect.side_effect = disconnect_other
    mock_establish_connection.side_effect = [mock_bleak_client, other_client]
    mock_async_ble_device_from_address.side_effect = (
        lambda _hass, address, **kwargs: BLEDevice(address, NAME, {"source": "local"})
    )
    first = entry(hass, model="10")
    assert await hass.config_entries.async_setup(first.entry_id)
    second = entry(hass, model="11", address=second_address)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    first_controller = hass.data[const.DOMAIN][first.entry_id].controller
    other_coordinator = hass.data[const.DOMAIN][second.entry_id]
    other_controller = other_coordinator.controller
    registry = er.async_get(hass)
    devices = [
        next(
            row.device_id
            for row in er.async_entries_for_config_entry(registry, e.entry_id)
            if row.device_id
        )
        for e in (first, second)
    ]

    async def hold() -> None:
        await hass.services.async_call(
            const.DOMAIN,
            "hold_control",
            {"device_id": devices, "control": "back_up", "duration": 0.65},
            blocking=True,
        )

    if interruption == "unsubscribed":
        await other_controller.stop_notify()
        with pytest.raises(ServiceValidationError):
            await hold()
    else:
        entered = asyncio.Event()
        write = first_controller._write_gatt_with_retry

        async def wait_for_writer(*args, **kwargs):
            entered.set()
            await write(*args, **kwargs)

        with patch.object(first_controller, "_write_gatt_with_retry", wait_for_writer):
            async with first_controller._ble_lock:
                pending = asyncio.create_task(hold())
                await asyncio.wait_for(entered.wait(), 2)
                if interruption == "stop":
                    await other_coordinator.async_stop_command()
                else:
                    await other_controller.async_discover_capabilities()
                    await other_controller.start_notify()
            with pytest.raises(ServiceValidationError):
                await pending

    assert written(mock_bleak_client) == []
    assert written(other_client) == ([app.frame("stop")] if interruption == "stop" else [])
    for configured in (second, first):
        await hass.config_entries.async_unload(configured.entry_id)


@pytest.fixture
async def softide_pair_and_bed(
    hass, request, mock_establish_connection, mock_async_ble_device_from_address,
    enable_custom_integrations,
):
    addresses = (ADDRESS, "AA:BB:CC:DD:01:83", "AA:BB:CC:DD:01:84")
    clients = {
        addr: MagicMock(spec=BleakClient, address=addr, is_connected=True, services=gatt())
        for addr in addresses
    }

    async def connect(_cls, device, *args, **kwargs):
        client = clients[device.address]

        async def disconnect():
            client.is_connected = False

        client.is_connected = True
        client.disconnect.side_effect = disconnect
        return client

    mock_establish_connection.side_effect = connect
    mock_async_ble_device_from_address.side_effect = (
        lambda _hass, address, **kwargs: BLEDevice(address, NAME, {"source": "local"})
    )
    pair_id = "pair_softide_test"
    pair_entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Softide pair",
        unique_id=pair_id,
        version=5,
        minor_version=3,
        data={
            const.CONF_BED_TYPE: "softide",
            const.CONF_PAIR_ID: pair_id,
            const.CONF_PAIR_MODE: const.PAIR_MODE_SEPARATE_ADDRESS,
            const.CONF_PAIR_CHILDREN: [
                {**data(model), "address": addr, "side": side}
                for model, addr, side in zip(("3", "10"), addresses[:2], ("left", "right"), strict=True)
            ],
            const.CONF_PAIR_MEMBER_ADDRESSES: list(addresses[:2]),
            "pair_connection_mode": const.PAIR_CONNECTION_MODE_CONCURRENT,
        },
    )
    pair_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(pair_entry.entry_id)
    standalone_type = getattr(request, "param", None)
    address = addresses[2]
    if standalone_type == "lattoflex":
        device = lattoflex_receiver(request.getfixturevalue("bluez_transport"), address=address)
        clients[address] = device.client
        standalone = MockConfigEntry(
            domain=const.DOMAIN, title="Lattoflex", unique_id=address, version=5, minor_version=3,
            data=lattoflex_selection(address),
        )
        standalone.add_to_hass(hass)
    elif standalone_type == "myside":
        route = richmat.TRANSPORTS["w1"]
        clients[address].services = _tool().FakeServices(
            {
                "services": {route.service_uuid: [route.write_uuid, route.notify_uuid]},
                "properties": {route.write_uuid: ["write"], route.notify_uuid: ["notify"]},
            }
        )
        standalone = MockConfigEntry(
            domain=const.DOMAIN,
            title="My Side",
            unique_id=address,
            version=5,
            minor_version=3,
            data={
                "address": address,
                "name": "My Side",
                const.CONF_BED_TYPE: "myside",
                const.CONF_PROTOCOL_VARIANT: "79",
                const.CONF_DISABLE_ANGLE_SENSING: True,
            },
        )
        standalone.add_to_hass(hass)
    else:
        standalone = entry(hass, model="11", address=address)
    assert await hass.config_entries.async_setup(standalone.entry_id)
    await hass.async_block_till_done()
    registry = dr.async_get(hass)
    child = registry.async_get_child_device_by_identifier(
        (const.DOMAIN, ADDRESS), pair_entry.entry_id
    )
    single_device = registry.async_get_device_by_identifier(
        (const.DOMAIN, addresses[2]), standalone.entry_id
    )
    assert child is not None and single_device is not None
    pair = hass.data[const.DOMAIN][pair_entry.entry_id]
    yield pair, child.parent_device_id, single_device.id, list(clients.values()), standalone
    for configured in (standalone, pair_entry):
        await hass.config_entries.async_unload(configured.entry_id)


@pytest.mark.parametrize("order", ("pair", "pair_first", "standalone_first"))
async def test_hold_with_softide_pair_respects_physical_selection(hass, softide_pair_and_bed, order):
    pair, pair_id, single_id, clients, _ = softide_pair_and_bed
    assert pair.connection_mode == const.PAIR_CONNECTION_MODE_CONCURRENT
    times = [[], [], []]

    def record(clock):
        async def write(*args, **kwargs):
            clock.append(asyncio.get_running_loop().time())
        return write

    for client, clock in zip(clients, times, strict=True):
        client.write_gatt_char.side_effect = record(clock)
    target_ids = {
        "pair": [pair_id],
        "pair_first": [pair_id, single_id],
        "standalone_first": [single_id, pair_id],
    }
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN,
            "hold_control",
            {"device_id": target_ids[order], "control": "back_up", "duration": 0.1},
            blocking=True,
        )
    expected = [app.frame("back_up"), app.frame("stop")]
    assert written(clients[0]) == written(clients[1]) == expected
    assert times[0][0] == pytest.approx(times[1][0], abs=0.001, rel=0)
    if order == "pair":
        clients[2].write_gatt_char.assert_not_awaited()
    else:
        assert written(clients[2]) == expected
        assert (times[0][0] < times[2][0]) == (order == "pair_first")


async def test_pair_only_hold_fences_replaced_peer_before_first_frame(hass, softide_pair_and_bed):
    pair, pair_id, _, clients, _ = softide_pair_and_bed
    left, right = (pair.children[side].controller for side in ("left", "right"))
    left_waiting, right_waiting, left_settled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    left_write, right_write = left._write_gatt_with_retry, right._write_gatt_with_retry

    async def write_left(*args, **kwargs):
        left_waiting.set()
        try:
            await left_write(*args, **kwargs)
        finally:
            left_settled.set()

    async def write_right(*args, **kwargs):
        right_waiting.set()
        await right_write(*args, **kwargs)

    with (
        patch.object(left, "_write_gatt_with_retry", write_left),
        patch.object(right, "_write_gatt_with_retry", write_right),
    ):
        async with right._ble_lock:
            async with left._ble_lock:
                pending = asyncio.create_task(
                    hass.services.async_call(
                        const.DOMAIN, "hold_control",
                        {"device_id": [pair_id], "control": "back_up", "duration": 0.1},
                        blocking=True,
                    )
                )
                await asyncio.wait_for(left_waiting.wait(), 2)
                await asyncio.wait_for(right_waiting.wait(), 2)
                await right.async_discover_capabilities()
                await right.start_notify()
            await asyncio.wait_for(left_settled.wait(), 2)
        with pytest.raises(HomeAssistantError):
            await pending
    assert all(
        frame == app.frame("stop") for client in clients[:2] for frame in written(client)
    )
    clients[2].write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("softide_pair_and_bed", ["myside"], indirect=True)
@pytest.mark.parametrize(
    "interruption", (None, "stop", "subscription", "replacement", "late_replacement")
)
async def test_myside_first_hold_checks_softide_pair(hass, softide_pair_and_bed, interruption):
    pair, pair_id, myside_id, clients, standalone = softide_pair_and_bed
    myside = hass.data[const.DOMAIN][standalone.entry_id].controller
    assert myside is not None
    entered = asyncio.Event()
    send = myside._send

    async def send_flat(*args, **kwargs):
        entered.set()
        return await send(*args, **kwargs)

    async def replace_right_hold():
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": [pair_id], "side": "right", "control": "back_down", "duration": 0.1},
            blocking=True,
        )

    async def replace_on_flat(_char, frame, **kwargs):
        if frame == richmat.function(myside_app.PRESETS["flat"][0]):
            await replace_right_hold()

    if interruption == "late_replacement":
        clients[2].write_gatt_char.side_effect = replace_on_flat
    with patch.object(myside, "_send", send_flat):
        async with myside._ble_lock:
            pending = asyncio.create_task(
                hass.services.async_call(
                    const.DOMAIN, "hold_control",
                    {"device_id": [myside_id, pair_id], "control": "flat", "duration": 0.1},
                    blocking=True,
                )
            )
            await asyncio.wait_for(entered.wait(), 5)
            clients[2].write_gatt_char.reset_mock()
            if interruption == "stop":
                await hass.services.async_call(
                    const.DOMAIN, "stop_all", {"device_id": [pair_id]}, blocking=True
                )
            elif interruption == "subscription":
                right = pair.children["right"].controller
                await right.async_discover_capabilities()
                await right.start_notify()
            elif interruption == "replacement":
                await replace_right_hold()
        if interruption in (None, "late_replacement"):
            await pending
        else:
            with pytest.raises(ServiceValidationError):
                await pending

    if interruption in (None, "late_replacement"):
        assert written(clients[2]) == [richmat.function(myside_app.PRESETS["flat"][0])]
    else:
        clients[2].write_gatt_char.assert_not_awaited()
    if interruption is None:
        assert all(
            written(client) == [app.frame("flat"), app.frame("stop")] for client in clients[:2]
        )
    elif interruption in ("replacement", "late_replacement"):
        assert written(clients[0]) == []
        assert written(clients[1]) == [app.frame("back_down"), app.frame("stop")]
    else:
        expected = [app.frame("stop")] if interruption == "stop" else []
        assert all(written(client) == expected for client in clients[:2])


async def test_softide_pair_first_hold_survives_stop_on_later_target(hass, softide_pair_and_bed):
    pair, pair_id, later_id, clients, _ = softide_pair_and_bed
    left_started, right_started = asyncio.Event(), asyncio.Event()
    settle_left = asyncio.Event()

    async def left_write(_char, frame, **kwargs):
        if frame == app.frame("flat"):
            left_started.set()
            await settle_left.wait()

    async def right_write(_char, frame, **kwargs):
        if frame == app.frame("flat"):
            right_started.set()

    clients[0].write_gatt_char.side_effect = left_write
    clients[1].write_gatt_char.side_effect = right_write
    right = pair.children["right"].controller
    async with right._ble_lock:
        pending = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN, "hold_control",
                {"device_id": [pair_id, later_id], "control": "flat", "duration": 0.1},
                blocking=True,
            )
        )
        await asyncio.wait_for(left_started.wait(), 2)
        await hass.services.async_call(
            const.DOMAIN, "stop_all", {"device_id": [later_id]}, blocking=True
        )
    try:
        await asyncio.wait_for(right_started.wait(), 2)
    finally:
        settle_left.set()
        await pending

    assert all(written(client) == [app.frame("flat"), app.frame("stop")] for client in clients[:2])
    assert written(clients[2]) == [app.frame("stop")]


@pytest.mark.parametrize("softide_pair_and_bed", ["lattoflex"], indirect=True)
@pytest.mark.parametrize(
    "outcome", ("retry", "stop_while_busy", "busy_after_first", "failed", "timeout")
)
async def test_lattoflex_first_hold_rechecks_definitively_rejected_write(
    hass, softide_pair_and_bed, bluez_transport, outcome,
):
    _, pair_id, lattoflex_id, clients, _ = softide_pair_and_bed
    flat = bytes.fromhex("000e013f0000000000")
    write = clients[2]._backend._bus.call
    send = write.side_effect
    attempts = 0

    async def reply(message):
        nonlocal attempts
        if bytes(message.body[0]) == flat:
            attempts += 1
            if attempts == (2 if outcome == "busy_after_first" else 1):
                if outcome == "timeout":
                    raise TimeoutError
                if outcome in ("stop_while_busy", "busy_after_first"):
                    await hass.services.async_call(
                        const.DOMAIN, "stop_all", {"device_id": [pair_id]}, blocking=True
                    )
                return bluez_transport.rejected if outcome == "failed" else bluez_transport.busy
        return await send(message)

    write.side_effect = reply

    async def hold():
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": [lattoflex_id, pair_id], "control": "flat", "duration": 0.35},
            blocking=True,
        )

    if outcome == "retry":
        await hold()
        assert attempts >= 2
        assert all(written(client) == [app.frame("flat"), app.frame("stop")] for client in clients[:2])
    elif outcome == "stop_while_busy":
        with pytest.raises(ServiceValidationError):
            await hold()
        assert attempts == 1
        assert all(written(client) == [app.frame("stop")] for client in clients[:2])
    elif outcome == "busy_after_first":
        await hold()
        assert attempts >= 3
        assert all(written(client) == [app.frame("stop")] for client in clients[:2])
    else:
        with pytest.raises(TimeoutError if outcome == "timeout" else BleakError):
            await hold()
        assert attempts == 1
        assert all(written(client) == [] for client in clients[:2])


@pytest.mark.parametrize("upload_failure", (None, "reject", "timeout"))
async def test_no_data_parser_edge_uses_native_lane_and_superseded_program_is_fenced(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
    upload_failure,
):
    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    ctrl = c.controller
    sender, receive = mock_bleak_client.start_notify.await_args.args
    write_times = []

    async def record_write(_char, frame, **kwargs):
        write_times.append(asyncio.get_running_loop().time())
        if frame == app.frame("disable_uploads"):
            if upload_failure == "reject":
                raise BleakError("Receiver rejected upload-disable")
            if upload_failure == "timeout":
                await asyncio.sleep(1.2)

    with virtual_clock():
        await c.async_execute_controller_command(
            lambda controller: controller.perform("one_button_sleep")
        )
        await asyncio.sleep(482)
        mock_bleak_client.write_gatt_char.reset_mock()
        mock_bleak_client.write_gatt_char.side_effect = record_write
        for _ in range(19):
            await asyncio.sleep(2)
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
        pending = ctrl._followup
        assert pending is not None
        await pending
        assert written(mock_bleak_client) == automatic_rest_frames()
        if upload_failure is None:
            assert [at - write_times[0] for at in write_times] == pytest.approx(
                [0, 0.01, 0.2, 0.21, 0.8, 0.81, 1.4, 1.41]
            )
        assert asyncio.get_running_loop().time() - write_times[0] == pytest.approx(1.5)
        assert ctrl._state.active_program == "rest"
        # An already queued no-data response cannot end a newly started program.
        mock_bleak_client.write_gatt_char.reset_mock()
        ctrl._state.start("one_button_sleep", 0)
        ctrl._queue_rest(ctrl._link, ctrl._subscription)
        pending = ctrl._followup
        ctrl._state.start("one_button_sleep", 1)
        assert pending is not None
        await pending
        assert written(mock_bleak_client) == []
    await hass.config_entries.async_unload(e.entry_id)


async def test_profile_change_stops_original_session_before_next_refresh(hass, mock_bleak_client):
    c, ctrl = await connected(hass, mock_bleak_client)

    async def write(char, frame, **kwargs):
        if frame == app.frame("back_up"):
            hass.config_entries.async_update_entry(
                c.entry, data={**c.entry.data, const.CONF_PROTOCOL_VARIANT: "4"}
            )

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(ConnectionError):
        await ctrl.hold_control("back_up", 650)
    assert written(mock_bleak_client)[-1] == app.frame("stop")


async def test_frequency_initialization_persists_across_controller_recreation(
    hass, mock_bleak_client
):
    c, ctrl = await connected(hass, mock_bleak_client, prepare=True)
    await c._async_restore_app_state(ctrl)
    with virtual_clock():
        await ctrl.perform("massage_head")
    saved = ctrl.persisted_app_state
    assert saved == {"frequency_prepared": True}
    await c.async_write_app_state(ctrl, saved)
    replacement = bed.SoftideController(c, ctrl.profile)
    await c._async_restore_app_state(replacement)
    c._controller = replacement
    await replacement.async_discover_capabilities()
    await replacement.start_notify()
    mock_bleak_client.write_gatt_char.reset_mock()
    with virtual_clock():
        await replacement.perform("massage_head")
    assert app.frame("prepare_frequency") not in written(mock_bleak_client)


def test_moon_stops_admitting_new_samples_at_its_program_budget():
    state = SoftideState()
    state.start("one_button_sleep", 0)
    for i in range(96):
        assert not state.feed(codec.SoftideData(hr=62, br=14), "single", 482 + i * 2)
    for i in range(40):
        assert not state.feed(codec.SoftideData(), "single", 1000 + i * 2)
    assert state.moon.shown == 96 and state.moon.zero == 0


@pytest.mark.parametrize(
    ("action", "ending", "mode"),
    (
        ("one_button_sleep", "report", const.CONNECTION_MODE_IDLE),
        ("one_button_sleep", "countdown", const.CONNECTION_MODE_IDLE),
        ("one_button_sleep", "manual", const.CONNECTION_MODE_IDLE),
        ("smart_relaxation", "countdown", const.CONNECTION_MODE_IDLE),
        ("smart_relaxation", "manual", const.CONNECTION_MODE_IDLE),
        ("smart_relaxation", "stop", const.CONNECTION_MODE_IDLE),
        ("smart_relaxation", "stop", const.CONNECTION_MODE_RELEASE),
        ("smart_relaxation", "failed_stop", const.CONNECTION_MODE_IDLE),
        ("smart_relaxation", "failed_stop", const.CONNECTION_MODE_RELEASE),
    ),
)
async def test_sensor_program_keeps_link_past_idle_window_then_rest_releases_it(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    action,
    ending,
    mode,
    mock_async_ble_device_from_address,
):
    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass, model="3" if ending == "failed_stop" else "10")
    hass.config_entries.async_update_entry(e, data={**e.data, const.CONF_CONNECTION_MODE: mode})
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    c = hass.data[const.DOMAIN][e.entry_id]
    with virtual_clock(), patch.object(hass, "loop", asyncio.get_running_loop()):
        await c.async_execute_controller_command(lambda ctrl: ctrl.perform(action))
        assert c.controller.requires_persistent_connection
        expiry = c.controller._program_expiry
        assert expiry is not None
        await asyncio.sleep(50)
        mock_bleak_client.disconnect.assert_not_awaited()
        sender, receive = mock_bleak_client.start_notify.await_args.args
        mock_bleak_client.write_gatt_char.reset_mock()
        if ending == "report":
            receive(sender, bytearray(packet(3, Ftype=1, FuncF=0)))
        elif ending == "countdown":
            remaining = (960 if action == "one_button_sleep" else 600) - 50
            receive(sender, bytearray(packet(hr=62, br=14)))
            await asyncio.sleep(remaining - 0.01)
            assert c.controller.requires_persistent_connection
            await asyncio.sleep(0.02)
            assert c.controller._state.last_moon is None
            assert c.controller._state.last_relax is None
            assert c.controller_state.get(bed.PROGRAM) is None
        elif ending in ("stop", "failed_stop"):
            if ending == "failed_stop":
                write_error = BleakError("STOP write rejected")
                mock_bleak_client.write_gatt_char.side_effect = write_error
                with pytest.raises(BleakError, match="STOP write rejected") as failed:
                    await c.async_stop_command()
                assert failed.value is write_error
                assert c.is_connected
            else:
                await c.async_stop_command()
            assert c.controller_state[bed.PROGRAM] is None
            assert expiry.cancelled()
            assert c.controller._program_expiry is None
        else:
            if action == "smart_relaxation":
                receive(sender, bytearray(packet(3, Ftype=1, FuncF=0)))
            assert c.controller.requires_persistent_connection
            started = asyncio.get_running_loop().time()
            await c.async_execute_controller_command(lambda ctrl: ctrl.perform("rest"))
            expected = 1.5 if action == "one_button_sleep" else 1.42
            assert asyncio.get_running_loop().time() - started == pytest.approx(expected)
        expected_frames = {
            "manual": [frame for _, frame in app.program("rest")],
            "stop": [app.frame("stop")],
            "failed_stop": [app.frame("stop")],
        }
        assert written(mock_bleak_client) == expected_frames.get(ending, [])
        assert not c.controller.requires_persistent_connection
        assert c._disconnect_timer is not None
        delay = 1 if mode == const.CONNECTION_MODE_RELEASE else 40
        assert c._disconnect_timer.when() - hass.loop.time() == pytest.approx(
            delay - 0.01 if ending == "countdown" else delay
        )
        # HA's eager task constructor requires its real loop. Check the virtual
        # deadline here, then drive the real expiry callback without a real wait.
        c._cancel_disconnect_timer()
    await c._async_idle_disconnect()
    mock_bleak_client.disconnect.assert_awaited_once()
    await hass.config_entries.async_unload(e.entry_id)


@pytest.mark.parametrize(
    ("replacement", "write_fails"),
    ((None, False), ("session", False), ("session", True), ("program", True)),
)
async def test_active_program_stop_settles_before_rearming_its_own_link(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    replacement,
    write_fails,
):
    mock_bleak_client.services = gatt()
    e = entry(hass, model="10")
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    c = hass.data[const.DOMAIN][e.entry_id]
    ctrl = c.controller
    entered, finish = asyncio.Event(), asyncio.Event()
    write_error = BleakError("STOP write rejected") if write_fails else None

    async def write(char, frame, **kwargs):
        assert frame == app.frame("stop")
        entered.set()
        await finish.wait()
        if write_error is not None:
            raise write_error

    with virtual_clock(), patch.object(hass, "loop", asyncio.get_running_loop()):
        await c.async_execute_controller_command(
            lambda controller: controller.perform("smart_relaxation")
        )
        assert ctrl.requires_persistent_connection and c._disconnect_timer is None
        mock_bleak_client.write_gatt_char.reset_mock(side_effect=True)
        mock_bleak_client.write_gatt_char.side_effect = write
        stop = asyncio.create_task(c.async_stop_command())
        await entered.wait()
        if not write_fails:
            stop.cancel()
            await asyncio.sleep(0)
            stop.cancel()
            await asyncio.sleep(0)
        assert not stop.done()
        assert c._disconnect_timer is None
        replacement_timer = None
        if replacement == "session":
            # Rediscovery during a submitted old write gives the same controller
            # a new GATT generation, subscription and idle deadline.
            c._position_connection_generation += 1
            await ctrl.async_discover_capabilities()
            await ctrl.start_notify()
            sender, receive = mock_bleak_client.start_notify.await_args.args
            receive(sender, bytearray(packet(hr=70, br=18)))
            c.resume_disconnect_timer()
            replacement_timer = c._disconnect_timer
            assert replacement_timer is not None
            await asyncio.sleep(0.25)
        elif replacement == "program":
            # A new program can supersede the state STOP retired on this subscription.
            ctrl._state.start("one_button_sleep", asyncio.get_running_loop().time())

        with patch.object(c, "resume_disconnect_timer", wraps=c.resume_disconnect_timer) as resume:
            finish.set()
            if write_error is None:
                with pytest.raises(asyncio.CancelledError):
                    await stop
            else:
                with pytest.raises(BleakError) as failed:
                    await stop
                assert failed.value is write_error
            if replacement is None:
                resume.assert_called_once_with()
            else:
                resume.assert_not_called()

        assert written(mock_bleak_client) == [app.frame("stop")]
        if replacement == "session":
            assert c._disconnect_timer is replacement_timer
            assert c.controller_state[bed.HEART] == 70
        elif replacement == "program":
            assert ctrl._state.active_program == "one_button_sleep"
            assert c._disconnect_timer is None
        else:
            assert c._disconnect_timer is not None
            assert c._disconnect_timer.when() - hass.loop.time() == pytest.approx(40)
        c._cancel_disconnect_timer()
    await hass.config_entries.async_unload(e.entry_id)


@pytest.mark.parametrize("interrupt", (False, True))
async def test_smart_relaxation_delayed_start_is_fenced(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    interrupt,
):
    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass, model="10")
    assert await hass.config_entries.async_setup(e.entry_id)
    coordinator = hass.data[const.DOMAIN][e.entry_id]
    controller = coordinator.controller
    sender, receive = mock_bleak_client.start_notify.await_args.args
    with virtual_clock():
        start = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.perform("smart_relaxation")
            )
        )
        await asyncio.sleep(1.45)
        assert written(mock_bleak_client) == [frame for _, frame in app.program("smart_relaxation")]
        assert not start.done()
        receive(sender, bytearray(packet(hr=62, br=14)))
        assert controller._state.last_relax is None
        if interrupt:
            await coordinator.async_stop_command()
        await start
        receive(sender, bytearray(packet(hr=64, br=15)))
        assert controller._state.last_relax == (None if interrupt else (64, 15))
        assert controller.requires_persistent_connection is not interrupt
        if interrupt:
            assert controller._program_expiry is None
    await hass.config_entries.async_unload(e.entry_id)


@pytest.mark.parametrize("unavailable", ("_softide_disable_uploads", "_softide_program"))
async def test_care_entities_and_dispatch_exclude_unreachable_sensor_stop(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, unavailable
):
    mock_bleak_client.services = gatt()
    e = entry(hass, route="care")
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    entities = [v for v in er.async_get(hass).entities.values() if v.config_entry_id == e.entry_id]
    assert not any(v.unique_id.endswith(unavailable) for v in entities)
    with pytest.raises(ServiceValidationError):
        await c.async_execute_controller_command(lambda ctrl: ctrl.perform("disable_uploads"))
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    await hass.config_entries.async_unload(e.entry_id)


async def test_direct_reports_use_ble_name_and_do_not_require_receiver_time_dvid(
    hass, mock_bleak_client
):
    c, ctrl = await connected(hass, mock_bleak_client)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    receive(sender, bytearray(b'{"code":3,"data":{"FuncF":1,"Tim":6000}}'))
    assert c.controller_state[MASSAGE_TIMER_MINUTES] == 2
    c._record_observed_ble_device_name("unrelated bed")
    receive(sender, bytearray(packet(3, FuncF=1, Tim=18000)))
    assert c.controller_state[MASSAGE_TIMER_MINUTES] == 2
    c._record_observed_ble_device_name(NAME)
    receive(sender, bytearray(packet(3, device="receiverTime identity", FuncF=1, Tim=18000)))
    assert c.controller_state[MASSAGE_TIMER_MINUTES] == 4
    assert ctrl._state.active_program is None


async def test_replacement_first_write_retires_old_moon_consumer(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
):
    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    ctrl = c.controller
    sender, receive = mock_bleak_client.start_notify.await_args.args
    entities = [v for v in er.async_get(hass).entities.values() if v.config_entry_id == e.entry_id]
    entity = next(v for v in entities if v.unique_id.endswith("_softide_smart_relaxation"))
    with virtual_clock():
        await c.async_execute_controller_command(
            lambda controller: controller.perform("one_button_sleep")
        )
        ctrl._state.program_started = -1000
        for _ in range(18):
            await asyncio.sleep(2)
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
        assert ctrl._state.moon.shown == 18
        mock_bleak_client.write_gatt_char.reset_mock()
        first_frame = app.program("smart_relaxation")[0][1]
        injected = False
        consumers_at_replacement = []
        await asyncio.sleep(2)

        async def write(char, frame, **kwargs):
            nonlocal injected
            if frame == first_frame and not injected:
                injected = True
                consumers_at_replacement.append(ctrl._state.active_program)
                receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
                for _ in range(10):
                    await asyncio.sleep(0)

        mock_bleak_client.write_gatt_char.side_effect = write
        await hass.services.async_call(
            "button", "press", {"entity_id": entity.entity_id}, blocking=True
        )
        if ctrl._followup is not None:
            await ctrl._followup
        assert injected
        assert consumers_at_replacement == [None]
        assert written(mock_bleak_client) == [frame for _, frame in app.program("smart_relaxation")]
        assert ctrl._state.active_program == "smart_relaxation"
    await hass.config_entries.async_unload(e.entry_id)


async def test_stop_during_program_target_write_never_commits_host_program(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
):
    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    ctrl = c.controller
    sender, receive = mock_bleak_client.start_notify.await_args.args
    target_entered, settle = asyncio.Event(), asyncio.Event()
    original_cancel = asyncio.Event()

    async def write(char, frame, **kwargs):
        nonlocal original_cancel
        if frame == app.program("one_button_sleep")[5][1]:
            original_cancel = c.cancel_command
            target_entered.set()
            await settle.wait()

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        task = asyncio.create_task(
            c.async_execute_controller_command(
                lambda controller: controller.perform("one_button_sleep")
            )
        )
        await target_entered.wait()
        stop = asyncio.create_task(c.async_stop_command())
        await original_cancel.wait()
        settle.set()
        await task
        await stop
        assert ctrl._state.active_program is None
        assert c.controller_state.get(bed.PROGRAM) is None
        assert not ctrl.requires_persistent_connection
        frames = written(mock_bleak_client)
        assert frames[-1] == app.frame("stop")
        for _ in range(19):
            await asyncio.sleep(2)
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
        assert ctrl._followup is None
        assert written(mock_bleak_client) == frames
    await hass.config_entries.async_unload(e.entry_id)


async def test_automatic_rest_waits_for_user_lane_and_rechecks_program_ownership(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
):
    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    ctrl = c.controller
    entered, finish = asyncio.Event(), asyncio.Event()
    running_cancel = asyncio.Event()

    async def write(char, frame, **kwargs):
        nonlocal running_cancel
        if frame == app.frame("query"):
            running_cancel = c.cancel_command
            entered.set()
            await finish.wait()

    async def user(controller):
        await controller.perform("query")
        await controller.perform("smart_relaxation")

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        ctrl._state.start("one_button_sleep", 0)
        task = asyncio.create_task(c.async_execute_controller_command(user))
        await entered.wait()
        ctrl._queue_rest(ctrl._link, ctrl._subscription)
        pending = ctrl._followup
        for _ in range(10):
            await asyncio.sleep(0)
        assert c.command_scheduler.has_pending
        assert not running_cancel.is_set()
        finish.set()
        await task
        assert pending is not None
        await pending
        assert written(mock_bleak_client) == [app.frame("query")] + [
            frame for _, frame in app.program("smart_relaxation")
        ]
        assert ctrl._state.active_program == "smart_relaxation"
    await hass.config_entries.async_unload(e.entry_id)


@pytest.mark.parametrize("gap", ("ble_lock", "await"))
@pytest.mark.parametrize("change", ("moon_ended", "ble_name"))
async def test_automatic_rest_rechecks_before_first_ble_write(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
    gap,
    change,
):
    from custom_components.adjustable_bed.command_scheduler import current_command_context

    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    ctrl = c.controller
    sender, receive = mock_bleak_client.start_notify.await_args.args
    reached, resume = asyncio.Event(), asyncio.Event()
    with virtual_clock():
        await c.async_execute_controller_command(
            lambda controller: controller.perform("one_button_sleep")
        )
        ctrl._state.program_started = -1000
        for _ in range(18):
            await asyncio.sleep(2)
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
        await asyncio.sleep(2)
        mock_bleak_client.write_gatt_char.reset_mock()
        sleep = asyncio.sleep
        paused = False

        async def pause(delay, *args, **kwargs):
            nonlocal paused
            if (
                gap == "await"
                and delay == 0
                and current_command_context() is not None
                and not paused
            ):
                paused = True
                reached.set()
                await resume.wait()
            await sleep(delay, *args, **kwargs)

        if gap == "ble_lock":
            await ctrl._ble_lock.acquire()
        with patch.object(asyncio, "sleep", pause):
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
            pending = ctrl._followup
            assert pending is not None
            if gap == "await":
                await reached.wait()
            else:
                for _ in range(50):
                    if ctrl._ble_lock._waiters:
                        break
                    await sleep(0)
                assert ctrl._ble_lock._waiters
            assert c.command_scheduler.active is not None
            if change == "moon_ended":
                receive(sender, bytearray(packet(3, Ftype=1, FuncF=0)))
            else:
                c._record_observed_ble_device_name("other receiver")
            if gap == "ble_lock":
                ctrl._ble_lock.release()
            resume.set()
            await pending
        assert written(mock_bleak_client) == []
        assert ctrl._state.active_program != "rest"
    await hass.config_entries.async_unload(e.entry_id)


@pytest.mark.parametrize("after", range(1, 9))
async def test_automatic_rest_guards_every_remaining_frame_after_claim(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
    after,
):
    from custom_components.adjustable_bed.command_scheduler import current_command_context

    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    ctrl = c.controller
    sender, receive = mock_bleak_client.start_notify.await_args.args
    reached, resume = asyncio.Event(), asyncio.Event()
    with virtual_clock():
        await c.async_execute_controller_command(
            lambda controller: controller.perform("one_button_sleep")
        )
        ctrl._state.program_started = -1000
        for _ in range(18):
            await asyncio.sleep(2)
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
        await asyncio.sleep(2)
        mock_bleak_client.write_gatt_char.reset_mock()
        sleep = asyncio.sleep
        paused = False

        async def pause(delay, *args, **kwargs):
            nonlocal paused
            if (
                current_command_context() is not None
                and len(written(mock_bleak_client)) == after
                and delay == app.REQUEST_DELAY_MS / 1000
                and not paused
            ):
                paused = True
                reached.set()
                await resume.wait()
            await sleep(delay, *args, **kwargs)

        with patch.object(asyncio, "sleep", pause):
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
            pending = ctrl._followup
            assert pending is not None
            await reached.wait()
            c._record_observed_ble_device_name("other receiver")
            resume.set()
            await pending
        # Submitted writes settle; only original-session STOP cleanup may follow.
        expected = automatic_rest_frames()[:after]
        if after < 8:
            expected.append(app.frame("stop"))
        assert written(mock_bleak_client) == expected
        assert ctrl._state.active_program is None
        assert c.controller_state.get(bed.PROGRAM) is None
    await hass.config_entries.async_unload(e.entry_id)


async def test_automatic_disable_rechecks_claim_after_waiting_for_ble_lock(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    mock_async_ble_device_from_address,
):
    from custom_components.adjustable_bed.command_scheduler import current_command_context

    mock_async_ble_device_from_address.return_value.name = NAME
    mock_bleak_client.services = gatt()
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = hass.data[const.DOMAIN][e.entry_id]
    ctrl = c.controller
    sender, receive = mock_bleak_client.start_notify.await_args.args
    reached, resume = asyncio.Event(), asyncio.Event()
    with virtual_clock():
        await c.async_execute_controller_command(
            lambda controller: controller.perform("one_button_sleep")
        )
        ctrl._state.program_started = -1000
        for _ in range(18):
            await asyncio.sleep(2)
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
        await asyncio.sleep(2)
        mock_bleak_client.write_gatt_char.reset_mock()
        sleep = asyncio.sleep
        paused = False

        async def pause(delay, *args, **kwargs):
            nonlocal paused
            if (
                current_command_context() is not None
                and len(written(mock_bleak_client)) == 1
                and delay == app.REQUEST_DELAY_MS / 1000
                and not paused
            ):
                paused = True
                reached.set()
                await resume.wait()
            await sleep(delay, *args, **kwargs)

        with patch.object(asyncio, "sleep", pause):
            receive(sender, bytearray(packet(hr=0, br=0, lb=1)))
            pending = ctrl._followup
            assert pending is not None
            await reached.wait()
            await ctrl._ble_lock.acquire()
            resume.set()
            try:
                await sleep(0.02)
                for _ in range(50):
                    if ctrl._ble_lock._waiters:
                        break
                    await sleep(0)
                assert ctrl._ble_lock._waiters
                assert ctrl._state.active_program is None
                c._record_observed_ble_device_name("other receiver")
            finally:
                ctrl._ble_lock.release()
            await pending
        assert written(mock_bleak_client) == [app.frame("prepare_program"), app.frame("stop")]
    await hass.config_entries.async_unload(e.entry_id)


@pytest.mark.parametrize("suffix,response", (("", True), (":no_response", False)))
async def test_actual_wire_scenario_overrides_b002_without_changing_notify(suffix, response):
    scenario_id = "softide" if response else "softide:3:primary" + suffix
    snapshot = await _tool().capture_all([scenario_id], family="sleep_assistant")
    row = snapshot["scenarios"][scenario_id]
    assert not row.get("gaps") and not row.get("connect_error")
    properties = row["setup"]["gatt"]["properties"]
    assert properties[app.WRITE] == (["write"] if response else ["write-without-response"])
    assert properties[app.NOTIFY] == ["notify"]
    assert any(
        event[1] == app.NOTIFY and event[2] == "notify"
        for event in row["commands"]["connect"]["writes"]
    )
    frames = [
        write
        for command in row["commands"].values()
        for write in command.get("writes", ())
        if type(write[2]) is bool
    ]
    assert frames and all(write[1] == app.WRITE and write[2] is response for write in frames)
