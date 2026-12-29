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
from custom_components.adjustable_bed.errors import BedCommandTimedOutError
from custom_components.adjustable_bed.paired_topology import PairedSideError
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
    standalone_type = getattr(request, "param", None)
    pair_mode = (
        const.PAIR_CONNECTION_MODE_SEQUENTIAL
        if standalone_type == "sequential"
        else const.PAIR_CONNECTION_MODE_CONCURRENT
    )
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
            "pair_connection_mode": pair_mode,
        },
    )
    pair_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(pair_entry.entry_id)
    address = addresses[2]
    if standalone_type == "lattoflex":
        device = lattoflex_receiver(request.getfixturevalue("bluez_transport"), address=address)
        clients[address] = device.client
        standalone = MockConfigEntry(
            domain=const.DOMAIN, title="Lattoflex", unique_id=address, version=5, minor_version=3,
            data=lattoflex_selection(address),
        )
        standalone.add_to_hass(hass)
    elif standalone_type == "froli":
        pytest.importorskip("bleak.backends.bluezdbus.client")
        from tests.test_okin_legacy_remotes import receiver as froli_receiver
        from tests.test_okin_legacy_remotes import selection as froli_selection

        device = froli_receiver("r1")
        device.client.address = address
        clients[address] = device.client
        standalone = MockConfigEntry(
            domain=const.DOMAIN, title="Froli", unique_id=address, version=5, minor_version=3,
            data={
                **froli_selection(),
                "address": address,
                const.CONF_FROLI_REMOTE_RECEIVER: address,
            },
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
        if standalone_type == "release":
            hass.config_entries.async_update_entry(
                standalone,
                data={**standalone.data, const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_RELEASE},
            )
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


@pytest.mark.parametrize("softide_pair_and_bed", ["sequential"], indirect=True)
@pytest.mark.parametrize("both", (False, True))
async def test_mixed_hold_respects_sequential_pair_link(hass, softide_pair_and_bed, both):
    pair, pair_id, single_id, clients, _ = softide_pair_and_bed
    assert pair.connection_mode == const.PAIR_CONNECTION_MODE_SEQUENTIAL
    right_bed = pair.children["right"]
    right = dr.async_get(hass).async_get_child_device_by_identifier(
        (const.DOMAIN, right_bed.address), pair.entry.entry_id,
    )
    assert right is not None

    async def hold():
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": [pair_id if both else right.id, single_id],
             "control": "flat", "duration": 0.1},
            blocking=True,
        )

    if both:
        with pytest.raises(ServiceValidationError) as error:
            await hold()
        assert error.value.translation_key == "hold_needs_concurrent"
        assert all(written(client) == [] for client in clients)
    else:
        await right_bed.async_disconnect("idle")
        scope = frozenset({"*"})
        before_hold = right_bed.command_replacement_generation(scope)
        await hold()
        assert right_bed.command_replacement_generation(scope) == before_hold + 1
        assert written(clients[0]) == []
        assert all(
            written(client) == [app.frame("flat"), app.frame("stop")] for client in clients[1:]
        )


@pytest.mark.parametrize("softide_pair_and_bed", ["release"], indirect=True)
@pytest.mark.parametrize("valid", (True, False))
async def test_hold_retains_later_receiver_after_its_previous_hold_ends(
    hass, softide_pair_and_bed, valid,
):
    pair, pair_id, single_id, clients, standalone = softide_pair_and_bed
    started = asyncio.Event()
    released = asyncio.Event()
    disconnect = clients[2].disconnect.side_effect

    async def record(_char, frame, **kwargs):
        if frame == app.frame("back_up"):
            started.set()

    async def record_disconnect():
        await disconnect()
        released.set()

    async def hold(device_ids, control, duration):
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": device_ids, "control": control, "duration": duration},
            blocking=True,
        )

    clients[2].write_gatt_char.side_effect = record
    clients[2].disconnect.side_effect = record_disconnect
    previous = asyncio.create_task(hold([single_id], "back_up", 0.25))
    try:
        await asyncio.wait_for(started.wait(), 2)
        if valid:
            await hold([pair_id, single_id], "back_down", 2)
        else:
            await pair.children["right"].controller.stop_notify()
            with pytest.raises(ServiceValidationError) as refused:
                await hold([pair_id, single_id], "back_down", 2)
            assert refused.value.translation_key == "bed_changed"
    finally:
        await previous
    standalone_bed = hass.data[const.DOMAIN][standalone.entry_id]
    assert standalone_bed.is_connected
    assert not released.is_set()
    await asyncio.wait_for(released.wait(), 2)
    assert not clients[2].is_connected

    down = [app.frame("back_down")] * 7 + [app.frame("stop")] if valid else []
    assert written(clients[0]) == written(clients[1]) == down
    assert written(clients[2]) == [app.frame("back_up"), app.frame("stop"), *down]


@pytest.mark.parametrize("softide_pair_and_bed", ["sequential"], indirect=True)
@pytest.mark.parametrize(
    "outcome",
    (
        "reverse", "stop", "single_stop", "reopen_rejected", "peer_rejected", "peer_session_lost",
        "stop_failed", "stop_unconfirmed", "disconnect_failed",
    ),
)
async def test_mixed_sequential_reversal_checks_the_reopened_side(
    hass, softide_pair_and_bed, outcome, monkeypatch,
):
    pair, _, single_id, clients, standalone = softide_pair_and_bed
    right = pair.children["right"]
    other = hass.data[const.DOMAIN][standalone.entry_id]
    right_device = dr.async_get(hass).async_get_child_device_by_identifier(
        (const.DOMAIN, right.address), pair.entry.entry_id,
    )
    assert right_device is not None
    started = asyncio.Event()
    releasing = asyncio.Event()
    release = asyncio.Event()
    frames = []
    previous_session = None
    original_validate = bed.SoftideController.validate_hold_control
    cleanup_failed = outcome in ("stop_failed", "stop_unconfirmed", "disconnect_failed")

    def validate(controller, control, duration_ms):
        if control == "back_down":
            if outcome == "peer_rejected" and controller is other.controller:
                raise ValueError("Unsupported on the other bed")
            if (
                outcome == "reopen_rejected" and controller is right.controller
                and right.connection_generation != previous_session
            ):
                raise ValueError("Unavailable after reopening")
        original_validate(controller, control, duration_ms)

    async def record(_char, frame, **kwargs):
        assert not clients[0].is_connected
        frames.append((asyncio.get_running_loop().time(), frame))
        if frame == app.frame("back_up"):
            started.set()
        elif outcome in ("stop", "single_stop") and frame == app.frame("stop") and not releasing.is_set():
            releasing.set()
            await release.wait()
        elif outcome == "stop_failed" and frame == app.frame("stop") and not releasing.is_set():
            releasing.set()
            raise BleakError("Outgoing STOP failed")

    if outcome == "disconnect_failed":
        disconnect = right.async_disconnect

        async def fail_disconnect_once(reason, **kwargs):
            if reason == "sequential_switch" and not releasing.is_set():
                releasing.set()
                return False
            return await disconnect(reason, **kwargs)

        monkeypatch.setattr(right, "async_disconnect", fail_disconnect_once)

    async def hold(device_ids, control, duration):
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": device_ids, "control": control, "duration": duration},
            blocking=True,
        )

    async def stopped_reversal():
        with pytest.raises(ServiceValidationError) as error:
            await hold(selected_ids, "back_down", 0.25)
        assert error.value.translation_key == "action_stopped"

    monkeypatch.setattr(bed.SoftideController, "validate_hold_control", validate)
    clients[1].write_gatt_char.side_effect = record
    mixed_ids = [right_device.id, single_id]
    selected_ids = [right_device.id] if outcome == "single_stop" else mixed_ids
    with virtual_clock():
        previous = asyncio.create_task(hold([right_device.id], "back_up", 3))
        other_hold = (
            asyncio.create_task(hold([single_id], "back_up", 0.7))
            if outcome == "reopen_rejected" else None
        )
        try:
            await asyncio.wait_for(started.wait(), 2)
            previous_session = right.connection_generation
            await asyncio.sleep(0.1)
            requested = asyncio.get_running_loop().time()
            if outcome in ("stop", "single_stop"):
                async with asyncio.TaskGroup() as group:
                    group.create_task(stopped_reversal())
                    try:
                        await asyncio.wait_for(releasing.wait(), 4)
                        pair_stops, other_epoch = pair.stop_count("right"), other.stop_epoch
                        group.create_task(hass.services.async_call(
                            const.DOMAIN, "stop_all", {"device_id": selected_ids}, blocking=True,
                        ))
                        async with asyncio.timeout(1):
                            while pair.stop_count("right") == pair_stops or (
                                outcome == "stop" and other.stop_epoch == other_epoch
                            ):
                                await asyncio.sleep(0.001)
                    finally:
                        release.set()
            elif outcome == "reverse":
                await hold(mixed_ids, "back_down", 0.25)
            elif outcome == "stop_unconfirmed":
                await right.controller.stop_notify()
                with pytest.raises(ServiceValidationError) as rejected:
                    await hold(mixed_ids, "back_down", 0.25)
                assert rejected.value.translation_key == "bed_changed"
            elif cleanup_failed:
                with pytest.raises(PairedSideError) as rejected:
                    await hold(mixed_ids, "back_down", 0.25)
                right_error = rejected.value.side_errors["right"]
                if outcome == "stop_failed":
                    assert isinstance(right_error.__cause__, BleakError)
                else:
                    assert right_error.translation_key == "side_not_released"
            elif outcome == "peer_session_lost":
                await other.controller.stop_notify()
                with pytest.raises(ServiceValidationError) as rejected:
                    await hold(mixed_ids, "back_down", 0.25)
                assert rejected.value.translation_key == "bed_changed"
            else:
                with pytest.raises(ServiceValidationError, match=(
                    "Unavailable after reopening" if outcome == "reopen_rejected"
                    else "Unsupported on the other bed"
                )):
                    await hold(mixed_ids, "back_down", 0.25)
        finally:
            if cleanup_failed:
                with pytest.raises(PairedSideError) as ended:
                    await previous
                if outcome == "stop_unconfirmed":
                    assert ended.value.side_errors["right"].translation_key == "bed_stop_unconfirmed"
            else:
                await previous
            if other_hold is not None:
                await other_hold

    assert written(clients[0]) == []
    up, down, stop_frame = (app.frame(key) for key in ("back_up", "back_down", "stop"))
    collected = written(clients[1])
    if outcome in ("peer_rejected", "peer_session_lost"):
        assert collected == [up] * 10 + [stop_frame]
        assert written(clients[2]) == []
    elif outcome == "stop_unconfirmed":
        assert collected == [up]
        assert right.connection_generation == previous_session
        assert written(clients[2]) == []
    else:
        first_stop = next(at for at, frame in frames if frame == stop_frame)
        assert first_stop - requested < 0.2
        assert collected.count(up) == 1
        if outcome == "reverse":
            first_down = next(at for at, frame in frames if frame == down)
            assert first_down - requested < 0.35
            assert right.connection_generation == previous_session + 1
            assert collected == [up, stop_frame, down, stop_frame]
            assert written(clients[2]) == [down, stop_frame]
        else:
            assert down not in collected
            if outcome == "reopen_rejected":
                assert right.connection_generation == previous_session + 1
                assert written(clients[2]) == [up] * 3 + [stop_frame]
            elif cleanup_failed:
                assert right.connection_generation == previous_session
                assert written(clients[2]) == []
            else:
                assert right.connection_generation == previous_session
                assert written(clients[2]) == ([stop_frame] if outcome == "stop" else [])


@pytest.mark.parametrize(
    ("target", "softide_pair_and_bed", "outgoing", "incoming"),
    (
        ("left", "sequential", "hold_control", "hold_control"),
        ("right", "sequential", "hold_control", "hold_control"),
        ("standalone", "sequential", "hold_control", "hold_control"),
        ("standalone_batch", "sequential", "hold_control", "hold_control"),
        ("cold_peer", "sequential", "hold_control", "hold_control"),
        ("slow_cold_peer", "sequential", "hold_control", "hold_control"),
        ("concurrent_batch", None, "hold_control", "hold_control"),
        ("right", "sequential", "hold_control", "timed_move"),
        ("right", "sequential", "timed_move", "timed_move"),
        ("standalone", "sequential", "hold_control", "timed_move"),
        ("standalone", "sequential", "timed_move", "timed_move"),
    ),
    indirect=["softide_pair_and_bed"],
)
async def test_softide_reversal_requires_outgoing_stop(
    hass, softide_pair_and_bed, target, outgoing, incoming, monkeypatch, mock_establish_connection,
):
    pair, _, standalone_id, clients, standalone = softide_pair_and_bed
    other = hass.data[const.DOMAIN][standalone.entry_id]
    cold_peer = target in ("cold_peer", "slow_cold_peer")
    if cold_peer:
        assert await other.async_disconnect("intentional")
        monkeypatch.setattr(other, "_offline_controller", None)
        assert other.capability_controller is None
        if target == "slow_cold_peer":
            connect = mock_establish_connection.side_effect

            async def slow_connect(cls, device, *args, **kwargs):
                if device.address == other.address:
                    # Let the old hold finish and its STOP time out during preflight.
                    await asyncio.sleep(4.5)
                return await connect(cls, device, *args, **kwargs)

            mock_establish_connection.side_effect = slow_connect
    peer_generation = other.connection_generation
    side = "left" if target == "left" else "right"
    if target == "standalone_batch":
        assert await pair.children[side].async_connect()
    paired_device = dr.async_get(hass).async_get_child_device_by_identifier(
        (const.DOMAIN, pair.children[side].address), pair.entry.entry_id,
    )
    assert paired_device is not None
    paired = target in pair.children or cold_peer or target == "concurrent_batch"
    paired_error = paired and pair.connection_mode == const.PAIR_CONNECTION_MODE_SEQUENTIAL
    device_id = paired_device.id if paired else standalone_id
    paired_client = clients[0 if side == "left" else 1]
    client = paired_client if paired else clients[2]
    up, stop = app.frame("back_up"), app.frame("stop")
    started, releasing = asyncio.Event(), asyncio.Event()

    async def write(_char, frame, **_kwargs):
        if frame == up:
            started.set()
        if frame == stop and not releasing.is_set():
            releasing.set()
            await asyncio.Future()

    async def move(ids, service, direction, duration):
        fields = (
            {"control": f"back_{direction}", "duration": duration}
            if service == "hold_control"
            else {"motor": "back", "direction": direction, "duration_ms": round(duration * 1000)}
        )
        await hass.services.async_call(
            const.DOMAIN, service, {"device_id": ids, **fields}, blocking=True,
        )

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        previous = asyncio.create_task(move([device_id], outgoing, "up", 3))
        if cold_peer or target == "concurrent_batch":
            selected = [device_id, standalone_id]
        elif target == "standalone_batch":
            selected = [paired_device.id, device_id]
        else:
            selected = [device_id]
        error = PairedSideError if paired_error else BedCommandTimedOutError
        try:
            await asyncio.wait_for(started.wait(), 2)
            await asyncio.sleep(0.1)
            with pytest.raises(error) as rejected:
                await move(selected, incoming, "down", 0.25)
            if paired_error:
                assert isinstance(rejected.value.side_errors[side], BedCommandTimedOutError)
        finally:
            with pytest.raises(error):
                await previous
    assert written(client) == [up] * (10 if target == "slow_cold_peer" else 1) + [stop]
    assert all(not written(peer) for peer in clients if peer is not client)
    if cold_peer:
        assert other.connection_generation == peer_generation + 1


@pytest.mark.parametrize("softide_pair_and_bed", ["sequential"], indirect=True)
@pytest.mark.parametrize("cold", (False, True))
@pytest.mark.parametrize("peer_first", (False, True))
async def test_softide_mixed_hold_requires_outgoing_timed_stop(
    hass, softide_pair_and_bed, mock_establish_connection, monkeypatch, cold, peer_first,
):
    pair, _, standalone_id, clients, standalone = softide_pair_and_bed
    right = pair.children["right"]
    right_device = dr.async_get(hass).async_get_child_device_by_identifier(
        (const.DOMAIN, right.address), pair.entry.entry_id,
    )
    assert right_device is not None
    if cold:
        peer = hass.data[const.DOMAIN][standalone.entry_id]
        assert await peer.async_disconnect("intentional")
        monkeypatch.setattr(peer, "_offline_controller", None)
        assert peer.capability_controller is None
    selected = [standalone_id, right_device.id] if peer_first else [right_device.id, standalone_id]
    replacement = MagicMock(
        spec=BleakClient, address=right.address,
        is_connected=False, services=gatt(("write-without-response",)),
    )
    connect = mock_establish_connection.side_effect
    started, stopping = asyncio.Event(), asyncio.Event()
    up, stop = app.frame("back_up"), app.frame("stop")

    async def write(_char, frame, **_kwargs):
        if frame == up:
            started.set()
        elif frame == stop and not stopping.is_set():
            stopping.set()
            await asyncio.Future()

    async def reconnect(cls, device, *args, **kwargs):
        if device.address == right.address and started.is_set():
            replacement.is_connected = True
            return replacement
        return await connect(cls, device, *args, **kwargs)

    async def disconnect():
        replacement.is_connected = False

    replacement.disconnect.side_effect = disconnect
    clients[1].write_gatt_char.side_effect = write
    mock_establish_connection.side_effect = reconnect
    previous = asyncio.create_task(hass.services.async_call(
        const.DOMAIN, "timed_move", {
            "device_id": [right_device.id], "motor": "back", "direction": "up", "duration_ms": 650,
        }, blocking=True,
    ))
    try:
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.sleep(0.1)
        with pytest.raises(PairedSideError) as rejected:
            await hass.services.async_call(
                const.DOMAIN, "hold_control",
                {"device_id": selected, "control": "back_down", "duration": 0.2}, blocking=True,
            )
        assert isinstance(rejected.value.side_errors["right"], BedCommandTimedOutError)
    finally:
        with pytest.raises(PairedSideError) as outgoing:
            await previous
        assert isinstance(outgoing.value.side_errors["right"], BedCommandTimedOutError)
    sent = written(clients[1])
    assert stopping.is_set() and len(sent) >= 2
    assert sent == [up] * (len(sent) - 1) + [stop]
    assert all(not written(client) for client in (clients[0], clients[2], replacement))


@pytest.mark.parametrize(
    ("softide_pair_and_bed", "standalone_move", "pause_at", "replace_before_up"),
    (
        (None, True, "connect", False), (None, True, "prepare", False),
        ("sequential", False, "connect", False), (None, False, "prepare", False),
        (None, True, "prepare", True), ("sequential", False, "connect", True),
    ),
    indirect=["softide_pair_and_bed"],
)
async def test_softide_reversal_keeps_preparing_move_stop_result(
    hass, softide_pair_and_bed, mock_establish_connection, monkeypatch,
    standalone_move, pause_at, replace_before_up,
):
    pair, _, standalone_id, clients, standalone = softide_pair_and_bed
    single = hass.data[const.DOMAIN][standalone.entry_id]
    right = pair.children["right"]
    right_device = dr.async_get(hass).async_get_child_device_by_identifier(
        (const.DOMAIN, right.address), pair.entry.entry_id,
    )
    assert right_device is not None
    if standalone_move:
        outgoing, peer = single, right
        outgoing_id, peer_id = standalone_id, right_device.id
        outgoing_client, peer_client = clients[2], clients[1]
    else:
        outgoing, peer = right, single
        outgoing_id, peer_id = right_device.id, standalone_id
        outgoing_client, peer_client = clients[1], clients[2]
    assert await peer.async_disconnect("intentional")
    if pause_at == "connect":
        assert await outgoing.async_disconnect("intentional")
    assert outgoing.capability_controller is not None

    preparing, preflighting = asyncio.Event(), asyncio.Event()
    resume_outgoing, resume_peer = asyncio.Event(), asyncio.Event()
    stopped = asyncio.Event()
    connect = mock_establish_connection.side_effect
    prepare = bed.SoftideController.prepare_for_movement
    up, down, stop = (app.frame(action) for action in ("back_up", "back_down", "stop"))

    async def connect_receiver(cls, device, *args, **kwargs):
        if device.address == peer.address:
            preflighting.set()
            await resume_peer.wait()
        elif pause_at == "connect" and device.address == outgoing.address and not preparing.is_set():
            preparing.set()
            await resume_outgoing.wait()
        return await connect(cls, device, *args, **kwargs)

    async def prepare_receiver(controller):
        if pause_at == "prepare" and controller.client is outgoing_client and not preparing.is_set():
            preparing.set()
            await resume_outgoing.wait()
        await prepare(controller)

    async def write(_char, frame, **_kwargs):
        if frame == stop and up in written(outgoing_client) and not stopped.is_set():
            stopped.set()
            await asyncio.Future()

    mock_establish_connection.side_effect = connect_receiver
    monkeypatch.setattr(bed.SoftideController, "prepare_for_movement", prepare_receiver)
    outgoing_client.write_gatt_char.side_effect = write
    previous = asyncio.create_task(hass.services.async_call(
        const.DOMAIN, "timed_move",
        {"device_id": [outgoing_id], "motor": "back", "direction": "up", "duration_ms": 250},
        blocking=True,
    ))
    pending = None
    try:
        await asyncio.wait_for(preparing.wait(), 2)
        assert not written(outgoing_client)
        pending = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": [peer_id, outgoing_id], "control": "back_down", "duration": 0.2},
            blocking=True,
        ))
        await asyncio.wait_for(preflighting.wait(), 2)
        if replace_before_up:
            cycle = pair.sequential_cycle if not standalone_move else None
            if cycle is not None:
                replaced = cycle.replaced
            else:
                active = outgoing.command_scheduler.active
                assert active is not None
                replaced = active.context.cancel_event
            resume_peer.set()
            await asyncio.wait_for(replaced.wait(), 2)
            resume_outgoing.set()
            await asyncio.wait_for(asyncio.gather(previous, pending), 3)
            assert written(outgoing_client) == [down, stop]
            assert written(peer_client) == [down, stop]
            return

        resume_outgoing.set()
        prior = (await asyncio.gather(previous, return_exceptions=True))[0]
        if isinstance(prior, PairedSideError):
            prior = prior.side_errors["right"]
        assert isinstance(prior, BedCommandTimedOutError)
        assert written(outgoing_client) == [up, stop]
        resume_peer.set()
        with pytest.raises((BedCommandTimedOutError, PairedSideError)) as rejected:
            await pending
        failure = rejected.value
        if isinstance(failure, PairedSideError):
            failure = failure.side_errors["right"]
        assert isinstance(failure, BedCommandTimedOutError)
        assert written(outgoing_client) == [up, stop]
        assert not written(peer_client)
    finally:
        resume_outgoing.set()
        resume_peer.set()
        await asyncio.gather(previous, *([pending] if pending else []), return_exceptions=True)


@pytest.mark.parametrize(
    ("old_side", "new_side", "blocked_lane", "replace_before_up"),
    (
        ("right", "right", "side", False), ("both", "right", "group", False),
        ("right", "both", "side", False), ("both", "right", "group", True),
    ),
)
async def test_softide_reversal_keeps_concurrent_hold_admitted_before_locks(
    hass, softide_pair_and_bed, mock_establish_connection, old_side, new_side, blocked_lane, replace_before_up,
):
    pair, pair_id, peer_id, clients, standalone = softide_pair_and_bed
    right = pair.children["right"]
    right_device = dr.async_get(hass).async_get_child_device_by_identifier(
        (const.DOMAIN, right.address), pair.entry.entry_id,
    )
    assert right_device is not None
    peer = hass.data[const.DOMAIN][standalone.entry_id]
    assert await peer.async_disconnect("intentional")
    peer_connecting, connect_peer, stop_attempted = asyncio.Event(), asyncio.Event(), asyncio.Event()
    connect = mock_establish_connection.side_effect
    up, down, stop = (app.frame(action) for action in ("back_up", "back_down", "stop"))

    async def connect_receiver(cls, device, *args, **kwargs):
        if device.address == peer.address:
            peer_connecting.set()
            await connect_peer.wait()
        return await connect(cls, device, *args, **kwargs)

    async def write_right(_char, frame, **_kwargs):
        if frame == stop and up in written(clients[1]) and not stop_attempted.is_set():
            stop_attempted.set()
            await asyncio.Future()

    mock_establish_connection.side_effect = connect_receiver
    clients[1].write_gatt_char.side_effect = write_right
    topology = pair._topology
    lane = topology.group_lock if blocked_lane == "group" else topology.side_locks["right"]
    old_id = pair_id if old_side == "both" else right_device.id
    new_id = pair_id if new_side == "both" else right_device.id
    generation = pair.pair_cancel_generation("right", {"*"})
    previous = pending = None
    try:
        async with lane:
            previous = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "timed_move",
                {"device_id": [old_id], "motor": "back", "direction": "up", "duration_ms": 250},
                blocking=True,
            ))
            async with asyncio.timeout(2):
                while pair.pair_cancel_generation("right", {"*"}) == generation:
                    await asyncio.sleep(0)
            assert not right.command_scheduler.held_commands()
            pending = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "hold_control",
                {"device_id": [peer_id, new_id], "control": "back_down", "duration": 0.2},
                blocking=True,
            ))
            await asyncio.wait_for(peer_connecting.wait(), 2)
            if replace_before_up:
                group, = pair.concurrent_hold_groups("right")
                holds = [hold for _, hold in group.members.values()]
                assert all(hold.handle is None for hold in holds)
                connect_peer.set()
                async with asyncio.timeout(2):
                    while not all(hold.replaced for hold in holds):
                        await asyncio.sleep(0)
                if old_side == "both":
                    await asyncio.wait_for(asyncio.shield(pending), 3)

        if replace_before_up:
            await asyncio.wait_for(asyncio.gather(previous, pending), 3)
            assert not written(clients[0])
            assert written(clients[1]) == written(clients[2]) == [down, stop]
            return

        prior = (await asyncio.gather(previous, return_exceptions=True))[0]
        if isinstance(prior, PairedSideError):
            prior = prior.side_errors["right"]
        assert isinstance(prior, BedCommandTimedOutError)
        assert stop_attempted.is_set() and up in written(clients[1])
        connect_peer.set()
        with pytest.raises((BedCommandTimedOutError, PairedSideError, ServiceValidationError)) as rejected:
            await pending
        failure = rejected.value
        if isinstance(failure, ServiceValidationError):
            # Failure of a committed Both also dispatches a group STOP.
            assert old_side == "both" and failure.translation_key == "action_stopped"
        else:
            if isinstance(failure, PairedSideError):
                failure = failure.side_errors["right"]
            assert isinstance(failure, BedCommandTimedOutError)
        assert all(down not in written(client) for client in clients)
        assert not written(clients[2])
    finally:
        connect_peer.set()
        await asyncio.gather(*(task for task in (previous, pending) if task is not None), return_exceptions=True)


@pytest.mark.parametrize("left_outcome", ("failed_stop", "failed_after_right_settled", "unstarted", "independent"))
async def test_softide_right_and_peer_replacement_retires_the_outgoing_group(
    hass, softide_pair_and_bed, mock_establish_connection, monkeypatch, left_outcome,
):
    pair, pair_id, peer_id, clients, standalone = softide_pair_and_bed
    registry = dr.async_get(hass)
    left, right = [
        registry.async_get_child_device_by_identifier(
            (const.DOMAIN, pair.children[side].address), pair.entry.entry_id,
        )
        for side in ("left", "right")
    ]
    assert left is not None and right is not None
    peer = hass.data[const.DOMAIN][standalone.entry_id]
    assert await peer.async_disconnect("intentional")
    connect = mock_establish_connection.side_effect
    prepare = bed.SoftideController.prepare_for_movement
    peer_connecting, connect_peer = asyncio.Event(), asyncio.Event()
    resumed_left, left_paused, right_stop, peer_down = (
        asyncio.Event(), asyncio.Event(), asyncio.Event(), asyncio.Event(),
    )
    up, down, stop = (app.frame(action) for action in ("back_up", "back_down", "stop"))
    failing_stop = left_outcome in {"failed_stop", "failed_after_right_settled"}
    right_already_settled = left_outcome == "failed_after_right_settled"

    async def connect_receiver(cls, device, *args, **kwargs):
        if device.address == peer.address:
            peer_connecting.set()
            await connect_peer.wait()
        return await connect(cls, device, *args, **kwargs)

    async def prepare_receiver(controller):
        if not failing_stop and controller.client is clients[0]:
            left_paused.set()
            await resumed_left.wait()
        await prepare(controller)

    async def write_left(_char, frame, **_kwargs):
        if failing_stop and frame == stop and not left_paused.is_set():
            left_paused.set()
            await resumed_left.wait()
            raise TimeoutError

    async def write_right(_char, frame, **_kwargs):
        if frame == stop:
            right_stop.set()

    async def write_peer(_char, frame, **_kwargs):
        if frame == down:
            peer_down.set()

    async def timed(device_id):
        await hass.services.async_call(
            const.DOMAIN, "timed_move",
            {"device_id": [device_id], "motor": "back", "direction": "up", "duration_ms": 250},
            blocking=True,
        )

    mock_establish_connection.side_effect = connect_receiver
    monkeypatch.setattr(bed.SoftideController, "prepare_for_movement", prepare_receiver)
    clients[0].write_gatt_char.side_effect = write_left
    clients[1].write_gatt_char.side_effect = write_right
    clients[2].write_gatt_char.side_effect = write_peer
    independent = left_outcome == "independent"
    topology = pair._topology
    lane = topology.side_locks["right"] if independent else topology.group_lock
    generation = pair.pair_cancel_generation("right", {"*"})
    tasks = []
    outgoing = replacement = None

    def reverse():
        task = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": [peer_id, right.id], "control": "back_down", "duration": 0.2},
            blocking=True,
        ))
        tasks.append(task)
        return task

    try:
        async with lane:
            previous = asyncio.create_task(timed(right.id if independent else pair_id))
            tasks.append(previous)
            if independent:
                tasks.append(asyncio.create_task(timed(left.id)))
            async with asyncio.timeout(2):
                while pair.pair_cancel_generation("right", {"*"}) == generation:
                    await asyncio.sleep(0)
            if not independent:
                outgoing, = pair.concurrent_hold_groups("right")
            if not right_already_settled:
                replacement = reverse()
                await asyncio.wait_for(peer_connecting.wait(), 2)
        await asyncio.wait_for(asyncio.gather(left_paused.wait(), right_stop.wait()), 2)
        if right_already_settled:
            assert outgoing is not None
            _, right_admission = outgoing.members["right"]
            assert right_admission.handle is not None
            await asyncio.wait_for(asyncio.shield(right_admission.handle.future), 2)
            replacement = reverse()
            await asyncio.wait_for(peer_connecting.wait(), 2)
        connect_peer.set()
        assert replacement is not None
        if outgoing is not None:
            _, left_admission = outgoing.members["left"]
            async with asyncio.timeout(2):
                while not (left_admission.replaced or peer_down.is_set()):
                    await asyncio.sleep(0)
            assert left_admission.replaced

        if failing_stop:
            assert not peer_down.is_set()
            resumed_left.set()
            with pytest.raises(PairedSideError) as failed:
                await previous
            assert isinstance(failed.value.side_errors["left"], BedCommandTimedOutError)
            with pytest.raises(PairedSideError) as rejected:
                await replacement
            assert isinstance(rejected.value.side_errors["left"], BedCommandTimedOutError)
            assert all(down not in written(client) for client in clients)
        else:
            if independent:
                await asyncio.wait_for(peer_down.wait(), 2)
            else:
                assert not peer_down.is_set()
            resumed_left.set()
            await asyncio.wait_for(asyncio.gather(*tasks), 3)
            assert written(clients[0]) == ([up, stop] if independent else [])
            assert written(clients[1]) == [up, stop, down, stop]
            assert written(clients[2]) == [down, stop]
    finally:
        connect_peer.set()
        resumed_left.set()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("softide_pair_and_bed", ["sequential"], indirect=True)
@pytest.mark.parametrize("peer_session", ("stale", "disconnected", "rolled", "valid"))
async def test_softide_reversal_preflights_both_active_sequential_pairs(
    hass, softide_pair_and_bed, mock_establish_connection, peer_session,
):
    pair, _, _, clients, _ = softide_pair_and_bed
    addresses = ("AA:BB:CC:DD:01:85", "AA:BB:CC:DD:01:86")
    peer_clients = {
        address: MagicMock(spec=BleakClient, address=address, is_connected=True, services=gatt())
        for address in addresses
    }
    original_connect = mock_establish_connection.side_effect

    async def connect(cls, device, *args, **kwargs):
        if device.address not in peer_clients:
            return await original_connect(cls, device, *args, **kwargs)
        client = peer_clients[device.address]

        async def disconnect():
            client.is_connected = False

        client.is_connected = True
        client.disconnect.side_effect = disconnect
        return client

    mock_establish_connection.side_effect = connect
    peer_entry = MockConfigEntry(
        domain=const.DOMAIN, title="Softide peer", unique_id="softide_peer",
        version=5, minor_version=3,
        data={
            **pair.entry.data,
            const.CONF_PAIR_ID: "softide_peer",
            const.CONF_PAIR_MEMBER_ADDRESSES: list(addresses),
            const.CONF_PAIR_CHILDREN: [
                {**child, "address": address}
                for child, address in zip(pair.entry.data[const.CONF_PAIR_CHILDREN], addresses, strict=True)
            ],
        },
    )
    peer_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(peer_entry.entry_id)
    await hass.async_block_till_done()
    other = hass.data[const.DOMAIN][peer_entry.entry_id]
    registry = dr.async_get(hass)
    selected = []
    for parent in (pair, other):
        device = registry.async_get_child_device_by_identifier(
            (const.DOMAIN, parent.children["right"].address), parent.entry.entry_id,
        )
        assert device is not None
        selected.append(device.id)
    right_clients = (clients[1], peer_clients[addresses[1]])
    started = {client.address: asyncio.Event() for client in right_clients}
    frames = []
    up, down, stop = (app.frame(action) for action in ("back_up", "back_down", "stop"))

    for client in right_clients:
        def record(_char, frame, *, address=client.address, **_kwargs):
            frames.append(frame)
            if frame == up:
                started[address].set()

        client.write_gatt_char.side_effect = record

    async def hold(ids, control, duration):
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": ids, "control": control, "duration": duration}, blocking=True,
        )

    try:
        valid = peer_session == "valid"
        with virtual_clock():
            previous = [asyncio.create_task(hold([device_id], "back_up", 3)) for device_id in selected]
            try:
                await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started.values())), 2)
                await asyncio.sleep(0.1)
                if valid:
                    await hold(selected, "back_down", 0.25)
                elif peer_session == "rolled":
                    controller = other.children["right"].controller
                    original_session = controller.command_capability_session
                    assert original_session is not None
                    await controller.async_discover_capabilities()
                    await controller.start_notify()
                    assert controller.command_capability_session is not None
                    assert controller.command_capability_session is not original_session
                    with pytest.raises(PairedSideError) as rejected:
                        await hold(selected, "back_down", 0.25)
                    assert rejected.value.side_errors["right"].translation_key == "bed_stop_unconfirmed"
                else:
                    if peer_session == "stale":
                        await other.children["right"].controller.stop_notify()
                    else:
                        right_clients[1].is_connected = False
                    with pytest.raises(ServiceValidationError) as rejected:
                        await hold(selected, "back_down", 0.25)
                    assert rejected.value.translation_key == "bed_changed"
            finally:
                await previous[0]
                if valid:
                    await previous[1]
                else:
                    with pytest.raises(PairedSideError) as ended:
                        await previous[1]
                    assert ended.value.side_errors["right"].translation_key == "bed_stop_unconfirmed"
        if valid:
            assert frames[:frames.index(down)] == [up, up, stop, stop]
            assert all(written(client) == [up, stop, down, stop] for client in right_clients)
        else:
            assert written(right_clients[0]) == [up] * 10 + [stop]
            assert written(right_clients[1]) == [up]
    finally:
        await hass.config_entries.async_unload(peer_entry.entry_id)


@pytest.mark.parametrize("leased", (False, True))
@pytest.mark.parametrize("softide_pair_and_bed", (None, "sequential"), indirect=True)
@pytest.mark.parametrize("replacement", ("hold_control", "timed_move"))
async def test_softide_pair_reverses_during_active_hold(hass, softide_pair_and_bed, leased, replacement):
    pair, pair_id, _, clients, _ = softide_pair_and_bed
    sequential = pair.connection_mode == const.PAIR_CONNECTION_MODE_SEQUENTIAL
    if sequential:
        left = pair.children["left"]
        device = dr.async_get(hass).async_get_child_device_by_identifier(
            (const.DOMAIN, left.address), pair.entry.entry_id,
        )
        assert device is not None
        pair_id = device.id
        assert await left.async_connect()
    started = asyncio.Event()
    frames = []

    async def write(_char, frame, **kwargs):
        frames.append((asyncio.get_running_loop().time(), frame))
        if frame == app.frame("back_up"):
            started.set()

    async def move(service, direction, duration, generation):
        lease = {"hold_owner": "card", "hold_generation": generation} if leased else {}
        fields = (
            {"control": f"back_{direction}", "duration": duration}
            if service == "hold_control"
            else {"motor": "back", "direction": direction, "duration_ms": round(duration * 1000)}
        )
        await hass.services.async_call(
            const.DOMAIN, service, {"device_id": [pair_id], **fields, **lease},
            blocking=True,
        )

    clients[0].write_gatt_char.side_effect = write
    # Reconnecting imports the already loaded controller. Keep that work on
    # the virtual clock so a real executor cannot race the 250 ms lease.
    with patch.object(hass, "async_add_import_executor_job", _tool()._run_inline), virtual_clock():
        active = asyncio.create_task(move("hold_control", "up", 1.2, 1))
        try:
            await asyncio.wait_for(started.wait(), 2)
            await asyncio.sleep(0.1)
            reversal = asyncio.get_running_loop().time()
            await move(replacement, "down", 0.25, 2)
        finally:
            await active

    assert next(at for at, frame in frames if frame == app.frame("back_down")) - reversal < 0.35
    expected = [app.frame(key) for key in ("back_up", "stop", "back_down", "stop")]
    assert written(clients[0]) == expected
    assert written(clients[1]) == ([] if sequential else expected)


@pytest.mark.parametrize("softide_pair_and_bed", ["froli"], indirect=True)
async def test_mixed_hold_reconnects_froli_without_replacing_itself(hass, softide_pair_and_bed):
    _, pair_id, froli_id, clients, standalone = softide_pair_and_bed
    froli = hass.data[const.DOMAIN][standalone.entry_id]
    await froli.async_disconnect("idle")
    scope = frozenset({"*"})
    before_hold = froli.command_replacement_generation(scope)

    bus = clients[2]._backend._bus
    bus.call = AsyncMock(side_effect=bus.call)
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": [froli_id, pair_id], "control": "back_up", "duration": 0.25},
            blocking=True,
        )

    assert froli.command_replacement_generation(scope) == before_hold + 1
    frames = [bytes(call.args[0].body[0]).hex() for call in bus.call.await_args_list]
    assert frames[0] == "040200000001"
    assert frames[-1] == "040200000000"
    assert written(clients[0]) == written(clients[1]) == [app.frame("back_up"), app.frame("stop")]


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


@pytest.mark.parametrize("busy", (True, False))
async def test_mixed_hold_keeps_newer_standalone_movement(
    hass, mock_bleak_client, mock_establish_connection, mock_async_ble_device_from_address,
    enable_custom_integrations, bluez_transport, busy,
):
    latto = lattoflex_receiver(bluez_transport, address="AA:BB:CC:DD:01:83")
    mock_bleak_client.services = gatt()

    async def connect(_cls, device, *args, **kwargs):
        return latto.client if device.address == latto.client.address else mock_bleak_client

    mock_establish_connection.side_effect = connect
    mock_async_ble_device_from_address.side_effect = (
        lambda _hass, address, **kwargs: BLEDevice(address, NAME, {"source": "local"})
    )
    latto_entry = MockConfigEntry(
        domain=const.DOMAIN, title="Lattoflex", unique_id=latto.client.address,
        version=5, minor_version=3, data=lattoflex_selection(latto.client.address),
    )
    latto_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(latto_entry.entry_id)
    softide_entry = entry(hass, model="11")
    assert await hass.config_entries.async_setup(softide_entry.entry_id)
    registry = dr.async_get(hass)
    devices = [
        registry.async_get_device_by_identifier((const.DOMAIN, configured.unique_id), configured.entry_id)
        for configured in (latto_entry, softide_entry)
    ]
    assert all(device is not None for device in devices)
    target_ids = [device.id for device in devices]

    async def hold(targets, control, duration):
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": targets, "control": control, "duration": duration}, blocking=True,
        )

    write = latto.client._backend._bus.call
    send = write.side_effect
    flat = bytes.fromhex("000e013f0000000000")
    attempts = 0
    moving = asyncio.Event()
    newer = None

    async def softide_write(_char, frame, **kwargs):
        if frame == app.frame("back_down"):
            moving.set()

    async def reply(message):
        nonlocal attempts, newer
        if bytes(message.body[0]) == flat:
            attempts += 1
            if attempts == 1:
                newer = asyncio.create_task(hold(target_ids[1:], "back_down", 0.7))
                await moving.wait()
                if busy:
                    return bluez_transport.busy
        return await send(message)

    mock_bleak_client.write_gatt_char.side_effect = softide_write
    write.side_effect = reply
    try:
        with virtual_clock():
            if busy:
                with pytest.raises(ServiceValidationError) as error:
                    await hold(target_ids, "flat", 0.2)
                assert error.value.translation_key == "action_stopped"
                assert attempts == 1
            else:
                await hold(target_ids, "flat", 0.2)
                assert attempts >= 1
            assert newer is not None
            newer_was_active = not newer.done()
            await newer
        assert written(mock_bleak_client) == [app.frame("back_down")] * 3 + [app.frame("stop")]
        assert newer_was_active
    finally:
        if newer is not None and not newer.done():
            newer.cancel()
            await asyncio.gather(newer, return_exceptions=True)
        for configured in (softide_entry, latto_entry):
            await hass.config_entries.async_unload(configured.entry_id)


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
