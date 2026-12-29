"""Frozen A16 carrier vectors and offline Home Assistant session checks."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import astuple
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import pytest
import voluptuous as vol
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.keeson.sleep_assist_pro import SleepAssistProController
from custom_components.adjustable_bed.codec import keeson, sleep_assist_pro, sleep_assistant
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    CommandOutcome,
)
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import sleep_assist_pro as app
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from tests.form_helpers import finish_new_bed, shown_markers, start_new_bed, suggested
from tests.hold_lease_wire import _tool, virtual_clock

if TYPE_CHECKING:
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

FIXTURE = json.loads((Path(__file__).parent / "fixtures/sleep_assist_pro.json").read_text())
UPDATE = json.loads((Path(__file__).parent / "fixtures/sleep_assist_pro_1_2.json").read_text())
DEVICES: dict[sleep_assist_pro.Route, str] = {
    "p1": "BASE-I4.test",
    "p2": "KSBT012345678901",
    "p3": "KSBT012345678",
    "p4": "KSWF012345678901",
    "p5": "kSslBed_test",
}
_P3_CONFIGURATION = bytes.fromhex("8d14021a004433221188776655bbaa9988ffeeddcc00")
_P3_QUEEN = "1122334455667788"
_P3_KING = "8899aabbccddeeff"
_P3_BLUEZ_WRITER_PATH = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/service0001/char0002"


def _p3_recording(mode: int) -> bytearray:
    return bytearray((0x90, 0x05, 0x61, 0x65, 0x3D, mode, 0))


def _p3_mock_native_bluez(client, call) -> None:
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus

    client.services.get_characteristic(app.NORDIC_0001.write_uuid).obj = (_P3_BLUEZ_WRITER_PATH,)
    backend = Mock(spec=BleakClientBlueZDBus, is_connected=True, _mtu_size=None)
    backend._bus = SimpleNamespace(call=AsyncMock(side_effect=call))
    client._backend = backend

    async def write(characteristic, payload, *, response):
        await BleakClientBlueZDBus.write_gatt_char(backend, characteristic, payload, response)

    client.write_gatt_char.side_effect = write


def test_p3_sleep_configuration_matches_frozen_frames():
    assert sleep_assistant.storage(0) == b"600473653D0086"
    assert sleep_assistant.storage(1) == b"600473653D0185"
    assert sleep_assistant.storage_query() == b"610473653D3F46"
    assert sleep_assist_pro.sleep_gain("1a") == b"75041A001A0052"
    assert sleep_assist_pro.bed_leave(_P3_QUEEN, _P3_KING) == b"741311223344556677888899AABBCCDDEEFFF8"
    report = sleep_assist_pro.SleepConfiguration(2, "1a", "00", _P3_QUEEN, _P3_KING)
    assert sleep_assist_pro.sleep_configuration(_P3_CONFIGURATION) == report
    assert sleep_assist_pro.sleep_configuration(_P3_CONFIGURATION[:-1] + b"\xff") == report
    assert sleep_assist_pro.sleep_configuration(_P3_CONFIGURATION[:-1]) is None
    assert sleep_assist_pro.sleep_configuration(b"\x89" + _P3_CONFIGURATION[1:]) is None


@pytest.mark.parametrize(("value", "outcome"), [("00", b"75040000000086"), ("fF", b"7504FF00FF0088")])
def test_p3_sleep_gain_full_byte_range(value, outcome):
    assert sleep_assist_pro.sleep_gain(value) == outcome


@pytest.mark.parametrize(
    ("name", "chunks", "split", "expected"), UPDATE["realtime"],
    ids=[row[0] for row in UPDATE["realtime"]],
)
def test_ff02_realtime_vectors(name, chunks, split, expected):
    stream = sleep_assist_pro.RealtimeStream()
    assert [
        astuple(reading)
        for chunk in chunks
        for reading in stream.feed(
            bytes.fromhex(chunk) if isinstance(chunk, str) else chunk["repeat"].encode() * chunk["times"],
            split=split,
            now=0,
        )
    ] == [(side, heart, breath, tuple(status)) for side, heart, breath, status in expected]


@pytest.mark.parametrize("prefix", [b'{"data_hex":', b'{"data":{"heart":93}', b'{"data":{"he'])
def test_ff02_frame_deadline_allows_a_fresh_reading_after_truncation(prefix):
    stream = sleep_assist_pro.RealtimeStream()
    fresh = b'{"data":{"heart":72,"breath":17,"status":[2]}}'
    assert stream.feed(prefix, split=False, now=0) == ()
    assert stream.feed(fresh, split=False, now=1.2) == ()
    assert stream.feed(fresh, split=False, now=2.4) == (
        sleep_assist_pro.RealtimeReading(None, 72, 17, (2,)),
    )


@pytest.mark.parametrize(
    ("start", "end", "fragmented"),
    [(b"[", b"]", False), (b'{"wrapper":', b"}", True), (b'{[}', b"}", False)],
)
def test_ff02_does_not_reinterpret_nested_objects_as_readings(start, end, fragmented):
    stream = sleep_assist_pro.RealtimeStream()
    reading = b'{"data":{"heart":72,"breath":17,"status":[2]}}'
    if fragmented:
        assert stream.feed(start, split=False, now=0) == ()
        start = b""
    assert stream.feed(start + reading + end, split=False, now=0) == ()
    assert stream.feed(reading, split=False, now=0.1) == (
        sleep_assist_pro.RealtimeReading(None, 72, 17, (2,)),
    )


def test_ff02_keeps_a_valid_fragment_that_starts_with_an_inner_object():
    stream = sleep_assist_pro.RealtimeStream()
    assert stream.feed(b'{"data":', split=False, now=0) == ()
    assert stream.feed(b'{"heart":72,"breath":17,"status":[2]}}', split=False, now=1.9) == (
        sleep_assist_pro.RealtimeReading(None, 72, 17, (2,)),
    )


@pytest.mark.parametrize(("action", "inputs", "expected"), UPDATE["p3_setting_builders"])
def test_unchanged_p3_setting_builder_vectors(action, inputs, expected):
    match action:
        case "storage_set":
            actual = sleep_assistant.storage(inputs[0])
        case "storage_query":
            actual = sleep_assistant.storage_query()
        case "side_calibration":
            actual = sleep_assistant.gain("left", inputs[0])
        case _:
            raise AssertionError(action)
    assert actual.hex() == expected


def encode_key(route: str, values: list) -> bytes:
    word, *params = values
    device = params[0] if params else ""
    seconds = params[1] if len(params) > 1 else 0
    return sleep_assist_pro.key(
        cast("sleep_assist_pro.Route", route.lower()), word, device, epoch_seconds=seconds
    )


@pytest.mark.parametrize("vector", FIXTURE["vectors"], ids=lambda v: v["id"])
def test_frozen_vectors(vector):
    name = vector["action"]
    inputs = vector["inputs"]
    match name:
        case "simple_rgb":
            actual = keeson.rgb(tuple(inputs))
        case "smart_brightness":
            actual = sleep_assistant.light(inputs[0], query=len(inputs) > 1)
        case "smart_rgb":
            actual = sleep_assistant.rgb(1, 1, *inputs)
        case "bed_clock":
            actual = sleep_assistant.clock(inputs)
        case _:
            actual = encode_key(vector["protocol"], inputs)
    assert actual.hex() == vector["expected_bytes"]


@pytest.mark.parametrize(("action", "inputs", "expected"), UPDATE["transmit"])
def test_updated_transmit_vectors(action, inputs, expected):
    if action == "json_binary_query":
        actual = sleep_assist_pro.status_query(inputs[0], epoch_seconds=inputs[1])
    elif action == "json_binary_stop":
        actual = sleep_assist_pro.release("p5", inputs[0], epoch_seconds=inputs[1])
    else:
        actual = sleep_assist_pro.key("p2", inputs[0])
    assert actual.hex() == expected


@pytest.mark.parametrize(("payload", "expected"), UPDATE["feedback"])
def test_updated_ff02_vectors(payload, expected):
    result = sleep_assist_pro.json_binary_feedback(bytes.fromhex(payload))
    if expected is None:
        assert result is None
    else:
        assert result == sleep_assist_pro.Feedback(
            expected["lamp"], (expected["timer_index"] + 1) * 10,
        )


@pytest.mark.parametrize(
    ("protocol", "action", "inputs", "expected"),
    FIXTURE["keys"],
    ids=[f"{protocol}-{action}" for protocol, action, *_ in FIXTURE["keys"]],
)
def test_frozen_command_words(protocol, action, inputs, expected):
    names = {
        "foot_up": "feet_up",
        "foot_down": "feet_down",
        "tilt_up_or_side_b_head_up": "tilt_up",
        "tilt_down_or_side_b_head_down": "tilt_down",
        "bed_up_dawnhouse_layout": "bed_up",
        "bed_down_dawnhouse_layout": "bed_down",
        "zero_gravity": "zero_g",
        "massage_foot_zone_or_up": "massage_feet_up",
        "massage_head_zone_or_up": "massage_head_up",
        "massage_foot_down": "massage_feet_down",
        "anti_snore_preset": "anti_snore",
        "music_preset": "music",
        "relax_or_read_preset": "relax",
        "tv_preset": "tv",
        "one_button_sleep_or_bed_in": "bed_in",
        "demonstration_or_bed_out": "bed_out",
        "under_bed_light_toggle": "light_toggle",
    }
    assert app.WORDS[names.get(action, action)] == inputs[0]
    assert encode_key(protocol, inputs).hex() == expected


@pytest.mark.parametrize(("action", "data_hex", "expected"), FIXTURE["parsers"])
def test_frozen_feedback(action, data_hex, expected):
    data = bytes.fromhex(data_hex)
    match action:
        case "base_feedback":
            feedback = sleep_assist_pro.base_feedback(data)
            assert feedback is not None
            assert feedback.lamp == expected["lamp"]
            assert feedback.timer_minutes == expected["led"] * 10
        case "parse_base_long":
            feedback = sleep_assist_pro.base_feedback(data)
            assert feedback == sleep_assist_pro.Feedback(
                lamp=bool(expected["lamp_level"]), timer_minutes=10
            )
            assert sleep_assist_pro.base_feedback(data[:-1]) is None
        case "split_dd_ee":
            assert [chunk.hex() for chunk in sleep_assistant.split_notifications(data)] == expected
        case "smart_massage22":
            assert (
                sleep_assist_pro.smart_massage_timer(data, hardware_218=True)
                == expected["ui_seconds"]
            )
            assert sleep_assist_pro.smart_massage_timer(data, hardware_218=False) is None
        case "legacy_versions":
            assert {
                key: sleep_assistant.version_fields(data_hex, kind)
                for kind, key in enumerate(("bt", "mcu", "dsp"), 1)
            } == expected


def selected(route, controls, *, light=False, name=""):
    return app.selected(
        {
            const.CONF_BLE_DEVICE_NAME: DEVICES[route],
            const.CONF_PRODUCT_TYPE: name,
            const.CONF_HAS_LIGHT: light,
            app.CONF_CONTROLS: controls,
        }
    )


@pytest.mark.parametrize("route", DEVICES)
def test_discovery_is_a_candidate_without_replacing_other_apps(route):
    info = SimpleNamespace(
        name=DEVICES[route],
        address="AA:BB:CC:DD:EE:FF",
        service_uuids=[],
        manufacturer_data={},
        service_data={},
    )
    result = detect_bed_type_detailed(info)
    assert const.BED_TYPE_SLEEP_ASSIST_PRO in {result.bed_type, *(result.ambiguous_types or ())}
    assert result.bed_type != const.BED_TYPE_SLEEP_ASSIST_PRO or result.confidence == 0.3
    assert app.route_for_id(info.name) == route


def test_catalog_gates_are_explicit():
    assert app.route_for_id("ksbt1234567😀") == "p3"
    assert app.route_for_id("KSBTshort") is None
    for route, controls, name in [
        ("p1", ["dawnhouse"], "Dawn House"),
        ("p4", ["dawnhouse"], ""),
        ("p4", ["rgb"], ""),
        ("p3", ["dimmer"], ""),
        ("p2", ["dimmer"], "ErgoSportive"),
        ("p3", ["tilt", "side_b"], ""),
    ]:
        with pytest.raises(ValueError, match=app.CONF_CONTROLS):
            selected(route, controls, light=True, name=name)
    assert selected("p3", ["dimmer"], light=True, name="ErgoSportive").controls == {"dimmer"}


async def test_manual_app_flow_requires_identity_and_remote_controls(hass):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Sleep Assist Pro"})
    result = await flow.async_step_manual_entry({"address": "AA:BB:CC:DD:EE:FF"})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions(
        {const.CONF_BLE_DEVICE_NAME: "unknown receiver", app.CONF_CONTROLS: ["head"]},
    )
    assert result["errors"][const.CONF_BLE_DEVICE_NAME] == "sleep_assist_pro_invalid_selection"
    flow._finish_with_verify.assert_not_awaited()
    result = await flow.async_step_profile_questions(
        {
            const.CONF_BLE_DEVICE_NAME: DEVICES["p5"],
            app.CONF_CONTROLS: ["head"],
        },
    )
    result = await finish_new_bed(flow, result)
    assert result["type"] == "create_entry"
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[const.CONF_BED_TYPE] == const.BED_TYPE_SLEEP_ASSIST_PRO
    assert app.selected(saved).controls == {"head"}


def connected(profile, transports, *, receive_properties=None):
    mocked = _tool().FakeServices(
        {
            "services": {t.service_uuid: [t.write_uuid, t.notify_uuid] for t in transports},
            "properties": {
                **{t.write_uuid: ["write-without-response"] for t in transports},
                **{
                    t.notify_uuid: receive_properties or ["indicate" if profile.indication else "notify"]
                    for t in transports
                },
            },
        }
    )
    client = SimpleNamespace(
        services=mocked,
        is_connected=True,
        mtu_size=185,
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )
    updates = {}
    coordinator = SimpleNamespace(
        client=client,
        cancel_command=asyncio.Event(),
        motor_pulse_count=2,
        position_sides={},
        position_started_at=None,
        address="AA:BB:CC:DD:EE:FF",
        record_command_trace=lambda **_: None,
        handle_controller_state_updates=lambda *rows: updates.update(
            (update.key, update.value) for update in rows
        ),
    )
    controller = SleepAssistProController(cast("AdjustableBedCoordinator", coordinator), profile)
    return controller, coordinator, client, updates


def test_p3_settings_match_frozen_frames():
    assert sleep_assistant.bed_calibration(40, 60, 1800, 60).hex() == "aa0501090028003c08073c4155"
    assert sleep_assistant.anti_hours(6, 21) == b"7A0606000015000064"
    assert sleep_assistant.anti_hours(-1, 21) == b"7A063000001500001F"
    assert sleep_assist_pro.anti_snore_parameters(0, 0, 0, 0, 0) == b"781500" + b"0" * 28 + b"72"
    assert sleep_assist_pro.anti_snore_parameters(1, 2, 3, 4, 5) == bytes.fromhex(
        "373831353031303230303030303330303030303530303030303030303030303430303633"
    )
    assert sleep_assist_pro.extended_alarm(6, 6, 45, 0x80, 0, 1, 20) == b"7B0906062D008000110000149D"
    settings = sleep_assist_pro.anti_snore_settings(bytes.fromhex("840001000000120000340000000000560000"))
    assert settings == sleep_assist_pro.AntiSnoreSettings("high", (86, 18, 52, 1))


@pytest.mark.parametrize("route", ("p1", "p2", "p4", "p5"))
def test_sleep_routine_is_selectable_on_nonzero_routes(route):
    controller, _, _, _ = connected(selected(route, ["sleep_routine"]), (app.TRANSPORTS[route][0],))
    assert "sleep_assist_pro_sleep_routine" in {spec.key for spec in controller.controller_button_specs}
    with pytest.raises(ValueError, match=app.CONF_CONTROLS):
        selected("p3", ["sleep_routine"])


async def test_p3_composite_publish_and_alarm_slots(monkeypatch):
    controller, _, client, updates = connected(
        selected("p3", ["massage_timer"]), (app.NORDIC_0001,)
    )
    await controller.async_discover_capabilities()
    await controller.start_notify()
    char, receive = client.start_notify.call_args.args
    composite = bytearray(45)
    composite[2:4] = b"\x10\x9c"
    composite[17] = 0x60
    composite[23:27] = b"\xdd\xee\x00\x01"
    composite[39] = 0x02
    receive(char, composite)
    assert updates["sleep_assist_pro_sleep_routine"] is True
    assert updates[MASSAGE_TIMER_MINUTES] == 20

    now = datetime(2026, 11, 26, 6, 20, tzinfo=UTC)
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: now)
    await controller.set_timed_flat(20)
    await controller.configure_alarm(AlarmRequest(
        slot=1, enabled=True, hour=7, minute=30, weekdays=(0, 2), wake_action="zero_g",
        reference_time=now,
    ))
    await controller.set_timed_flat(0)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"7B0706062800800001C8", b"7B0701071E00100A013C", b"7B070600000000000077",
    ]


@pytest.mark.parametrize("route", DEVICES)
async def test_hold_cancellation_and_route_cleanup(route, monkeypatch):
    profile = selected(route, ["head"])
    transport = app.TRANSPORTS[route][-1]
    c, coordinator, client, _ = connected(profile, (transport,))
    await c.async_discover_capabilities()
    await c.start_notify()
    assert client.start_notify.call_args.args[0].uuid == transport.notify_uuid
    assert client.start_notify.call_args.kwargs.get("force_indicate", False) == profile.indication
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.keeson.sleep_assist_pro.time.time",
        lambda: 1700000000,
    )

    with virtual_clock() as clock:
        # Stop during the first packet. A split JSON command must settle its
        # existing tail before release, with no second movement packet.
        times = []

        def written(*_args, **_kwargs):
            times.append(clock.time())
            coordinator.cancel_command.set()

        client.write_gatt_char.side_effect = written
        with pytest.raises(asyncio.CancelledError):
            await c.hold_control("head_up", 2000)
    payloads = [call.args[1] for call in client.write_gatt_char.call_args_list]
    assert all(
        call.args[0].uuid == transport.write_uuid and not call.kwargs["response"]
        for call in client.write_gatt_char.call_args_list
    )
    frame = sleep_assist_pro.key(route, 1, profile.device_id, epoch_seconds=1700000000)
    release = sleep_assist_pro.release(route, profile.device_id, epoch_seconds=1700000000)
    assert b"".join(payloads) == frame + release
    assert max(map(len, payloads)) <= 20
    assert round((times[-1] - times[0]) * 1000) == 800


@pytest.mark.parametrize("route", ("p1", "p2", "p3"))
async def test_cancel_during_first_preset_release_preserves_both_writes(route):
    profile = selected(route, ["anti_snore"])
    ctrl, _, client, _ = connected(profile, (app.TRANSPORTS[route][-1],))
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    release = sleep_assist_pro.release(route, profile.device_id)
    started, finish = asyncio.Event(), asyncio.Event()
    times = []
    with virtual_clock() as clock:
        async def write(_char, data, *, response):
            if data == release:
                times.append(round(clock.time() * 1000))
                started.set()
                await finish.wait()

        client.write_gatt_char.side_effect = write
        hold = asyncio.create_task(ctrl.hold_control("anti_snore", 400))
        async with asyncio.timeout(3):
            await started.wait()
        hold.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await hold
    assert times == [1200, 1700]


@pytest.mark.parametrize("replace_link", [False, True])
async def test_cancelled_flat_releases_only_the_starting_p3_link(replace_link):
    profile = selected("p3", ["flat"])
    controller, coordinator, original, _ = connected(profile, (app.NORDIC_0001,))
    _, _, replacement, _ = connected(profile, (app.NORDIC_0001,))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    flat = bytes.fromhex("aa03000a00040100000008f2f355")
    release = bytes.fromhex("aa03000a00040100000000faf355")
    started, finish = asyncio.Event(), asyncio.Event()
    writes = []

    with virtual_clock() as clock:
        async def write(_char, data, *, response):
            writes.append((round(clock.time() * 1000), data))
            if data == flat:
                started.set()
                await finish.wait()

        original.write_gatt_char.side_effect = write
        tap = asyncio.create_task(controller.preset_flat())
        await started.wait()
        tap.cancel()
        if replace_link:
            coordinator.client = replacement
            await controller.async_discover_capabilities()
            await controller.start_notify()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await tap

    (first, _), *tail = writes
    assert tail == ([] if replace_link else [(first + 800, release)])
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("properties", "force_indicate"),
    [(["notify", "indicate"], False), (["indicate"], True)],
)
async def test_p5_subscription_accepts_existing_indication_only_receivers(
    properties, force_indicate, monkeypatch,
):
    profile = selected("p5", ["head"])
    controller, _, client, _ = connected(profile, (app.EE00,), receive_properties=properties)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    assert client.start_notify.await_args.args[0].uuid == app.EE00.notify_uuid
    assert client.start_notify.await_args.kwargs.get("force_indicate", False) is force_indicate

    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.keeson.sleep_assist_pro.time.time",
        lambda: 1700000000,
    )
    with virtual_clock():
        await controller.hold_control("head_up", 250)
    writes = client.write_gatt_char.await_args_list
    assert all(call.args[0].uuid == app.EE00.write_uuid for call in writes)
    assert b"".join(call.args[1] for call in writes) == (
        b'{"cmd":"AA010805010100000000F84D","id":"kSslBed_test","ts":1700000000,"type":12}'
        b'{"cmd":"AA050300040000","id":"kSslBed_test","ts":1700000000,"type":12}'
    )


@pytest.mark.parametrize(
    "outcome",
    [
        "rejected", "timed_out", "disconnected", "retired_subscription",
        "cancelled", "cancelled_during_rejection",
    ],
)
async def test_p5_optional_startup_query_preserves_connection_failures(outcome):
    profile = selected("p5", ["head"])
    controller, coordinator, client, _ = connected(profile, (app.EE00,))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    session = SimpleNamespace(is_current=lambda: client.is_connected)
    started, finish = asyncio.Event(), asyncio.Event()
    writes = []

    async def write(_char, data, *, response):
        writes.append(data)
        if data.startswith(b'{"cmd":"AA00030002'):
            if outcome == "cancelled_during_rejection":
                started.set()
                await finish.wait()
            if outcome == "timed_out":
                raise TimeoutError
            if outcome == "disconnected":
                client.is_connected = False
            if outcome == "retired_subscription":
                await controller.stop_notify()
                await controller.start_notify()
            raise BleakError("Receiver refused the status query")

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        if outcome == "cancelled":
            coordinator.cancel_command.set()
            with pytest.raises(asyncio.CancelledError):
                await controller.async_after_connect(session)
            assert not writes
        elif outcome == "cancelled_during_rejection":
            startup = asyncio.create_task(controller.async_after_connect(session))
            await started.wait()
            startup.cancel()
            finish.set()
            with pytest.raises(asyncio.CancelledError):
                await startup
            assert len(writes) == 1
        elif outcome in ("disconnected", "retired_subscription"):
            with pytest.raises(BedNotConnectedError):
                await controller.async_after_connect(session)
            assert len(writes) == 1
        else:
            await controller.async_after_connect(session)
            assert len(writes) == 1
            await controller.hold_control("head_up", 250)
            assert writes[1].startswith(b'{"cmd":"AA0108050101')
            writes.clear()
            await controller.stop_all()
            assert json.loads(b"".join(writes))["cmd"] == "AA050300040000"
            if outcome == "rejected":
                with pytest.raises(BleakError, match="Receiver refused the status query"):
                    await controller.refresh_bed_status()


@pytest.mark.parametrize(
    "end",
    [
        "task_cancel", "released", "expired", "release_then_stop",
        "released_refusal", "release_then_stop_refusal",
    ],
)
async def test_p5_held_preset_queries_on_normal_release_and_yields_to_stop(end, monkeypatch):
    profile = selected("p5", ["anti_snore"])
    controller, coordinator, client, _ = connected(profile, (app.EE00,))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.keeson.sleep_assist_pro.time.time",
        lambda: 1700000000,
    )
    started = asyncio.Event()
    status_started, finish_status = asyncio.Event(), asyncio.Event()
    packets = {}
    context = CommandContext(
        object(), coordinator.cancel_command, 0, "hold", CommandKind.HOLD, None, frozenset({"motion"}),
    )
    with virtual_clock() as clock:
        async def sent(_char, data, *, response):
            t = round(clock.time() * 1000)
            packets[t] = packets.get(t, b"") + data
            started.set()
            if (
                end.endswith("_refusal")
                and packets[t].startswith(b'{"cmd":"AA00030002') and data.endswith(b"}")
            ):
                if end == "release_then_stop_refusal":
                    status_started.set()
                    await finish_status.wait()
                raise BleakError("Receiver refused the status query")

        client.write_gatt_char.side_effect = sent
        with _CURRENT_COMMAND_CONTEXT.set(context):
            hold = asyncio.create_task(controller.hold_control("anti_snore", 1000))
        await started.wait()
        if end == "task_cancel":
            hold.cancel()
        else:
            context.request_cancel(CommandOutcome.EXPIRED if end == "expired" else CommandOutcome.RELEASED)
            if end == "release_then_stop":
                await asyncio.sleep(0.4)
                context.request_cancel(CommandOutcome.STOPPED)
            elif end == "release_then_stop_refusal":
                await status_started.wait()
                context.request_cancel(CommandOutcome.STOPPED)
                finish_status.set()
        with pytest.raises(asyncio.CancelledError):
            await hold
    first, *followups = packets
    assert json.loads(packets[first])["cmd"] == "AA010805010080000000794D"
    if end in ("released", "expired", "released_refusal", "release_then_stop_refusal"):
        assert followups == [first + 800]
        assert json.loads(packets[first + 800])["cmd"] == "AA00030002XXXX"
    else:
        assert not followups
    if end in ("released", "released_refusal"):
        assert context.cancel_reason is CommandOutcome.RELEASED
    if end.startswith("release_then_stop"):
        assert context.cancel_reason is CommandOutcome.STOPPED


@pytest.mark.parametrize(("action", "query_times"), [("flat", [1200]), ("zero_g", [1300, 2500])])
async def test_p5_status_refusal_after_a_delivered_tap_is_optional(action, query_times):
    controller, _, client, _ = connected(selected("p5", [action]), (app.EE00,))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    queries = []
    with virtual_clock() as clock:
        start = clock.time()

        def sent(_char, data, *, response):
            if data.startswith(b'{"cmd":"AA00030002'):
                queries.append(round((clock.time() - start) * 1000))
                raise BleakError("Receiver refused the status query")

        client.write_gatt_char.side_effect = sent
        await controller.run_action(action)
    assert client.write_gatt_char.await_args_list[0].args[1].startswith(b'{"cmd":"AA01080501')
    assert queries == query_times


async def test_service_order_and_retired_callback():
    c, coordinator, client, updates = connected(
        selected("p1", ["head"], light=True), (app.NORDIC_0020, app.NORDIC_0001)
    )
    await c.async_discover_capabilities()
    await c.start_notify()
    char, receive = client.start_notify.call_args.args
    assert char.uuid == app.NORDIC_0020.notify_uuid
    receive(char, bytearray.fromhex("a50b0f025800000000000000010000000000"))
    assert updates[UNDER_BED_LIGHTS_ON] is True
    c.on_disconnect()
    assert updates[UNDER_BED_LIGHTS_ON] is None
    receive(char, bytearray.fromhex("a50b0f025800000000000000010000000000"))
    assert updates[UNDER_BED_LIGHTS_ON] is None

    _, _, other_client, _ = connected(c.profile, (app.A00A,))
    coordinator.client = other_client
    with pytest.raises(BleakError, match="GATT roles"):
        await c.async_discover_capabilities()


@pytest.mark.parametrize(
    ("route", "name", "light", "controls", "frames"),
    [
        ("p2", "ErgoSportive", True, ["head"], ["00b0"]),
        ("p3", "", False, ["head"], []),
        (
            "p3", "ErgoSportive", True, ["dimmer"],
            ["aa03000a00040100000000faf355", "aa01000901210000020000d155"],
        ),
        ("p4", "", True, ["head"], []),
    ],
)
async def test_connect_hydrates_only_configured_remote_feedback(route, name, light, controls, frames):
    profile = selected(route, controls, name=name, light=light)
    transport = app.TRANSPORTS[route][0]
    controller, _, client, _ = connected(profile, (transport,))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    await controller.async_after_connect(SimpleNamespace(is_current=lambda: True))

    assert [call.args[1].hex() for call in client.write_gatt_char.call_args_list] == frames
    assert ("sleep_assist_pro_refresh_info" in {b.key for b in controller.controller_button_specs}) == (
        route == "p3"
    )


async def test_refresh_bed_information_uses_frozen_queries_and_accepts_only_valid_batch_records():
    controller, _, client, _ = connected(
        selected("p3", ["dimmer"], light=True, name="ErgoSportive"), (app.NORDIC_0001,)
    )
    await controller.async_discover_capabilities()
    await controller.start_notify()
    char, receive = client.start_notify.call_args.args
    vectors = FIXTURE["alarm_replies"]
    populated = bytearray.fromhex(vectors["zero_g"])
    empty = bytearray.fromhex(vectors["empty"])
    empty[3:5] = b"\xff\xff"  # Empty slots have no clock value to validate.
    disabled = bytearray(populated)
    disabled[8] = 0
    # Synthetic capacity response using the frozen 17-byte discriminator.
    capacity = bytearray.fromhex("ddee0a9f0000800000000000000000eedd")
    version = bytearray.fromhex("8b0000021800000105020900")
    receive(char, populated)
    assert controller.protocol_diagnostics == {}

    queries = FIXTURE["startup_queries"]
    capacity_query = queries["mcu_capacity"]
    brightness_query = next(v["expected_bytes"] for v in FIXTURE["vectors"] if v["id"] == "V11")
    writes = []
    with virtual_clock() as clock:
        def written(characteristic, data, *, response):
            assert characteristic.uuid == app.NORDIC_0001.write_uuid
            assert not response
            writes.append((round(clock.time() * 1000), data.hex()))
            if data.hex() == queries["alarm"]:
                receive(char, populated[:-1])
                for index, value in ((3, 255), (4, 60)):
                    invalid_time = bytearray(populated)
                    invalid_time[index] = value
                    receive(char, invalid_time)
                for record in (populated, empty, disabled, empty, empty, empty, populated):
                    receive(char, record)
            elif data.hex() == capacity_query[40:]:
                receive(char, capacity)
                receive(char, version)

        client.write_gatt_char.side_effect = written
        await controller.refresh_bed_information()

    assert writes == [
        (0, brightness_query),
        (700, capacity_query[:40]), (700, capacity_query[40:]),
        (800, brightness_query),
        (1300, capacity_query[:40]), (1300, capacity_query[40:]),
        (1300, queries["alarm"]),
    ]
    assert controller.protocol_diagnostics == {
        "versions": {"bt": "2.18", "mcu": "2.09", "dsp": "1.05"},
        "legacy_alarm_records": [
            {"hour": 20, "minute": 30, "action_code": 16, "week_mask": 64, "enabled": True},
            None,
            {"hour": 20, "minute": 30, "action_code": 16, "week_mask": 64, "enabled": False},
            None, None, None,
        ],
        "mcu_capacity_marker": 128,
    }
    controller.on_disconnect()
    receive(char, populated)
    receive(char, capacity)
    assert controller.protocol_diagnostics == {}


async def test_refresh_probes_stop_when_the_subscription_is_replaced():
    controller, _, client, _ = connected(
        selected("p3", ["dimmer"], light=True, name="ErgoSportive"), (app.NORDIC_0001,)
    )
    await controller.async_discover_capabilities()
    await controller.start_notify()

    async def written(_characteristic, data, *, response):
        if data == sleep_assistant.light():
            await controller.stop_notify()
            await controller.start_notify()

    client.write_gatt_char.side_effect = written
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await controller.refresh_bed_information()

    assert [call.args[1] for call in client.write_gatt_char.call_args_list] == [
        bytes.fromhex("aa01000901210000020000d155"),
    ]


@pytest.mark.parametrize("interruption", ["write_error", "write_timeout", "reply_timeout", "cancel"])
async def test_incomplete_alarm_read_cannot_be_completed_by_late_notifications(interruption):
    controller, coordinator, client, _ = connected(selected("p3", ["head"]), (app.NORDIC_0001,))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    char, receive = client.start_notify.call_args.args
    populated = bytearray.fromhex(FIXTURE["alarm_replies"]["zero_g"])
    empty = bytearray.fromhex(FIXTURE["alarm_replies"]["empty"])

    async def written(_characteristic, data, *, response):
        assert data == sleep_assistant.ALARM_QUERY
        for _ in range(5):
            receive(char, populated)
        if interruption == "write_error":
            raise BleakError("test transport failure")
        if interruption == "write_timeout":
            await asyncio.Future()
        if interruption == "cancel":
            asyncio.get_running_loop().call_later(0.1, coordinator.cancel_command.set)

    client.write_gatt_char.side_effect = written
    with virtual_clock() as clock:
        error = {"write_error": BleakError, "cancel": asyncio.CancelledError}.get(
            interruption, TimeoutError
        )
        with pytest.raises(error):
            await controller.refresh_bed_information()
        if interruption == "reply_timeout":
            assert clock.time() == pytest.approx(app.GATT_OPERATION_TIMEOUT_SECONDS)
        if interruption == "cancel":
            assert clock.time() == pytest.approx(0.1)
        for _ in range(6):
            receive(char, populated)
        assert "legacy_alarm_records" not in controller.protocol_diagnostics

        coordinator.cancel_command.clear()
        before = client.write_gatt_char.await_count
        # Resubscribing on the same physical connection cannot fence a delayed record.
        await controller.stop_notify()
        await controller.start_notify()
        with pytest.raises(ServiceValidationError) as blocked:
            await controller.refresh_bed_information()
        assert blocked.value.translation_key == "sleep_assist_pro_alarm_reconnect"
        assert client.write_gatt_char.await_count == before

        await controller.async_discover_capabilities()
        await controller.start_notify()
        current_char, current_receive = client.start_notify.call_args.args

        def new_batch(*args, **kwargs):
            receive(char, populated)
            for _ in range(6):
                current_receive(current_char, empty)

        client.write_gatt_char.side_effect = new_batch
        await controller.refresh_bed_information()
        assert controller.protocol_diagnostics["legacy_alarm_records"] == [None] * 6


@pytest.mark.parametrize(
    ("seconds", "minutes"), ((0, 0), (1, 10), (600, 10), (601, 20), (1200, 20), (1800, 30))
)
def test_reported_seconds_show_the_timer_they_belong_to(seconds, minutes):
    frame = b"\xa5\x0b\x0f" + seconds.to_bytes(2, "big") + bytes(13)
    feedback = sleep_assist_pro.base_feedback(frame)
    assert feedback is not None and feedback.timer_minutes == minutes


async def test_dawn_house_p5_exposes_in_out_only():
    c, _, client, _ = connected(selected("p5", ["dawnhouse"], name="DawnHouse"), (app.EE00,))
    assert c.held_control_options == ()
    assert {b.key for b in c.controller_button_specs if not b.diagnostic} == {
        "sleep_assist_pro_bed_in",
        "sleep_assist_pro_bed_out",
    }
    with pytest.raises(ServiceValidationError):
        await c.hold_control("bed_up", 500)
    assert not client.write_gatt_char.called


def test_smart_marker_free_timer_and_signed_lamp():
    frame = bytearray(19)
    frame[15] = 2
    assert sleep_assist_pro.smart_feedback(bytes(frame), hardware_218=False).timer_minutes == 20
    frame[:4] = b"\xdd\xee\x0f\x01"
    frame[14] = 0x80
    assert sleep_assist_pro.smart_feedback(bytes(frame), hardware_218=True).lamp is False
    frame[14] = 0x40
    assert sleep_assist_pro.smart_feedback(bytes(frame), hardware_218=True).lamp is True


async def test_native_entities_use_only_selected_remote_controls(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    entry = await _setup_native_pro(
        hass, mock_bleak_client, "p3", ["head", "tv", "rgb", "massage_timer"], light=True
    )
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime.controller, SleepAssistProController)
    entities = [
        row for row in er.async_get(hass).entities.values() if row.config_entry_id == entry.entry_id
    ]
    assert [row.translation_key for row in entities if row.domain == "cover"] == ["back"]
    assert any(row.translation_key == "sleep_assist_pro_rgb_intensity" for row in entities)
    assert not any("program_memory" in row.unique_id for row in entities)
    button = next(row for row in entities if row.unique_id.endswith("sleep_assist_pro_tv"))
    with virtual_clock():
        await hass.services.async_call(
            "button", "press", {"entity_id": button.entity_id}, blocking=True
        )
    frames = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
    assert frames[-2:] == [
        bytes.fromhex("aa03000a00040100400000baf355"),
        bytes.fromhex("aa03000a00040100000000faf355"),
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_rgb_requires_live_lamp_report_before_any_color_write():
    profile = selected("p3", ["rgb"], light=True)
    c, _, client, _ = connected(profile, (app.NORDIC_0001,))
    await c.async_discover_capabilities()
    await c.start_notify()
    char, receive = client.start_notify.call_args.args
    frame = bytearray(19)
    frame[0] = 0xDD
    receive(char, frame)
    with pytest.raises(ServiceValidationError, match="light is on"):
        await c.set_light_color((254, 253, 252))
    assert not client.write_gatt_char.called
    frame[14] = 0x40
    receive(char, frame)
    await c.set_light_color((254, 253, 252))
    assert (
        client.write_gatt_char.call_args.args[1].hex() == "aa010010000a01000000000101bb01020331ef55"
    )
    await c.set_rgb_intensity("60")
    assert client.write_gatt_char.call_args.args[1] == sleep_assistant.rgb(1, 1, 0, 1, 1)


async def _setup_native_pro(
    hass, client, route, controls, *, light=False, name="", saved=None,
    write_properties=("write",), transport=None,
):
    from homeassistant.const import CONF_ADDRESS, CONF_NAME
    from pytest_homeassistant.common import MockConfigEntry

    data = {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
        CONF_NAME: "Bedroom",
        const.CONF_BED_TYPE: const.BED_TYPE_SLEEP_ASSIST_PRO,
        const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_BLE_DEVICE_NAME: DEVICES[route],
        app.CONF_CONTROLS: controls,
        const.CONF_HAS_LIGHT: light,
        const.CONF_PRODUCT_TYPE: name,
        **(saved or {}),
    }
    profile = app.selected(data)
    transport = transport or app.TRANSPORTS[profile.route][0]
    client.services = _tool().FakeServices(
        {
            "services": {transport.service_uuid: [transport.write_uuid, transport.notify_uuid]},
            "properties": {
                transport.write_uuid: list(write_properties),
                transport.notify_uuid: ["indicate" if profile.indication else "notify"],
            },
        }
    )
    if profile.indication:
        client.start_notify.side_effect = None  # The default mock only takes notify arguments.
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Bedroom", unique_id=data[CONF_ADDRESS], data=data
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


_PICKER_DEVICES = {
    "64": "KSBT03CZ12345678",
    "69": "KSBTOBD212345678",
    "73": "KSBTOBD112345678",
    "74": "KSBT0QC112345678",
    "75": "KSBT0RC112345678",
    "76": "KSBT0RC212345678",
}
_PICKER_AXES = {"head": "back", "foot": "legs", "side_b_head": "head", "lumbar": "lumbar"}
_PICKER_BUTTONS = {
    "flat": "preset_flat",
    "zero_gravity": "preset_zero_g",
    "anti_snore_preset": "sleep_assist_pro_anti_snore",
    "relax_or_read_preset": "sleep_assist_pro_relax",
    "tv_preset": "sleep_assist_pro_tv",
    "demonstration_or_bed_out": "sleep_assist_pro_demonstration",
    "massage_timer": "sleep_assist_pro_massage_timer",
    "massage_head_zone": "sleep_assist_pro_massage_head_up",
    "massage_foot_zone": "sleep_assist_pro_massage_feet_up",
    "under_bed_light_toggle": "sleep_assist_pro_light_toggle",
}


async def test_older_sleep_assist_profile_cannot_enable_p5_readings(hass):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    await start_new_bed(flow, "typed", const.BED_TYPE_SLEEP_ASSIST_PRO, "AA:BB:CC:DD:EE:FF")
    result = await flow.async_step_profile_questions({
        const.CONF_BLE_DEVICE_NAME: DEVICES["p2"],
        app.CONF_MODEL: "76",
        app.CONF_SLEEP_LAYOUT: "split",
    })
    assert result["errors"] == {app.CONF_SLEEP_LAYOUT: "sleep_assist_pro_realtime_unavailable"}


@pytest.mark.parametrize(
    ("side", "left_only", "right_only"),
    [("none", "unknown", "unknown"), ("left", "on", "off"), ("right", "off", "on"), ("both", "on", "on")],
)
async def test_p3_recording_setup_and_receiver_state(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    side, left_only, right_only,
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    flow_result = await start_new_bed(
        flow, "typed", const.BED_TYPE_SLEEP_ASSIST_PRO, "AA:BB:CC:DD:EE:FF",
    )
    assert app.CONF_RECORDING_SIDE not in shown_markers(flow_result)
    fields = {
        const.CONF_BLE_DEVICE_NAME: DEVICES["p3"],
        app.CONF_CONTROLS: ["head"],
    }
    p3 = await flow.async_step_profile_questions(fields)
    assert suggested(p3, app.CONF_RECORDING_SIDE) == "none"
    result = await flow.async_step_profile_questions({app.CONF_RECORDING_SIDE: side})
    assert (await finish_new_bed(flow, result))["type"] == "create_entry"
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[app.CONF_RECORDING_SIDE] == side

    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", [], saved=saved)
    registry = er.async_get(hass)
    recording = registry.async_get_entity_id(
        "binary_sensor", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_recording",
    )
    registry.async_update_entity(recording, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    char, receive = client.start_notify.await_args.args
    assert hass.states.get(recording).state == "unknown"
    assert char.uuid == app.NORDIC_0001.notify_uuid

    for raw, state, label in [
        (0, "off", "off"), (2, left_only, "left_only"), (1, "on", "all"),
        (2, left_only, "left_only"), (1, "on", "all"), (3, right_only, "right_only"),
        (0, "off", "off"), (3, right_only, "right_only"), (0, "off", "off"),
    ]:
        receive(char, _p3_recording(raw))
        observed = hass.states.get(recording)
        assert observed.state == state
        assert observed.attributes["recording_mode"] == label
    for invalid in (_p3_recording(1)[:-1], _p3_recording(4)):
        receive(char, invalid)
        assert hass.states.get(recording).state == "off"

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    new_char, new_receive = client.start_notify.await_args.args
    receive(char, _p3_recording(1))
    assert hass.states.get(recording).state == "unknown"
    new_receive(new_char, _p3_recording(1))
    assert hass.states.get(recording).state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_non_p3_setup_rejects_recording_side(hass):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    result = await start_new_bed(flow, "typed", const.BED_TYPE_SLEEP_ASSIST_PRO, "AA:BB:CC:DD:EE:FF")
    fields = {
        const.CONF_BLE_DEVICE_NAME: DEVICES["p2"],
        app.CONF_CONTROLS: ["head"],
        app.CONF_RECORDING_SIDE: "left",
    }
    assert app.CONF_RECORDING_SIDE not in shown_markers(result)
    with pytest.raises(vol.Invalid):
        result["data_schema"](fields)
    with pytest.raises(ValueError, match=app.CONF_RECORDING_SIDE):
        app.selected(fields)


async def test_p3_recording_side_can_be_set_with_a_bundled_layout(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    initial = await start_new_bed(
        flow, "typed", const.BED_TYPE_SLEEP_ASSIST_PRO, "AA:BB:CC:DD:EE:FF",
    )
    assert app.CONF_RECORDING_SIDE not in shown_markers(initial)
    fields = {const.CONF_BLE_DEVICE_NAME: DEVICES["p3"], app.CONF_MODEL: "69"}
    p3 = await flow.async_step_profile_questions(fields)
    assert suggested(p3, app.CONF_RECORDING_SIDE) == "none"
    result = await flow.async_step_profile_questions(fields | {app.CONF_RECORDING_SIDE: "right"})
    assert (await finish_new_bed(flow, result))["type"] == "create_entry"
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[app.CONF_MODEL] == "69"
    assert saved[app.CONF_RECORDING_SIDE] == "right"

    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", [], saved=saved)
    registry = er.async_get(hass)
    recording = registry.async_get_entity_id(
        "binary_sensor", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_recording",
    )
    registry.async_update_entity(recording, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    char, receive = client.start_notify.await_args.args
    assert hass.states.get(recording).state == "unknown"
    receive(char, _p3_recording(2))
    assert hass.states.get(recording).state == "off"
    receive(char, _p3_recording(3))
    assert hass.states.get(recording).state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("action", "fields", "expected"),
    [
        ("sleep_gain", {"gain": "1b"}, b"75041B001B0050"),
        ("bed_leave", {"queen": _P3_QUEEN, "king": _P3_KING}, b"741311223344556677888899AABBCCDDEEFFF8"),
    ],
)
async def test_p3_calibration_waits_for_config_report_after_subscription(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    action, fields, expected,
):
    from homeassistant.helpers import device_registry as dr

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    client.mtu_size = 41
    entry = await _setup_native_pro(hass, client, "p3", ["head"])
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_disconnect()
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    reply = bytearray(_P3_CONFIGURATION)
    reply[5] = 0x14
    client.write_gatt_char.reset_mock()
    start_notify = client.start_notify.side_effect

    async def subscribe(char, receive):
        await start_notify(char, receive)
        loop = asyncio.get_running_loop()
        loop.call_later(0.2, receive, char, reply[:-1])
        loop.call_later(0.4, receive, char, reply)

    client.start_notify.side_effect = subscribe
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, f"sleep_assist_pro_apply_{action}",
            {"device_id": device.id, "confirmed": True, **fields}, blocking=True,
        )
        assert [call.args[1] for call in client.write_gatt_char.await_args_list if call.args[1] == expected] == [
            expected,
        ]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("end", ["stop", "disconnect", "timeout"])
async def test_p3_pending_calibration_drops_late_reports_after_interruption(
    hass, mock_coordinator_connected, mock_bleak_client, mock_establish_connection,
    enable_custom_integrations, end,
):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    client.mtu_size = 41
    entry = await _setup_native_pro(hass, client, "p3", ["head"])
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    stop = er.async_get(hass).async_get_entity_id(
        "button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_stop",
    )
    char, receive = client.start_notify.await_args.args
    disconnect = mock_establish_connection.await_args.kwargs["disconnected_callback"]
    controller = entry_runtime(hass, entry.entry_id).controller
    client.write_gatt_char.reset_mock()
    with virtual_clock() as clock:
        started = clock.time()
        pending = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_apply_sleep_gain",
            {"device_id": device.id, "gain": "1b", "confirmed": True}, blocking=True,
        ))
        await asyncio.sleep(0.05)
        assert not pending.done()
        if end == "stop":
            await hass.services.async_call("button", "press", {"entity_id": stop}, blocking=True)
            await pending
        elif end == "disconnect":
            client.is_connected = False
            disconnect(client)
            with pytest.raises(BedNotConnectedError):
                await pending
        else:
            with pytest.raises(ServiceValidationError, match="current sleep settings"):
                await pending
            assert clock.time() - started == pytest.approx(2)
        if end != "timeout":
            assert clock.time() - started < 2

        receive(char, bytearray(_P3_CONFIGURATION))
        if controller._recording_query is not None:
            await controller._recording_query
        assert all(not call.args[1].startswith(b"7504") for call in client.write_gatt_char.await_args_list)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("backend", "properties", "mtu", "capacity", "limiting_value"),
    [
        ("proxy", ("write-without-response",), 185, 20, "characteristic"),
        ("proxy", ("write-without-response",), 40, 182, "mtu"),
        ("proxy", ("write", "write-without-response"), 40, 20, "mtu"),
        ("bluez", ("write",), 23, 20, "characteristic"),
    ],
)
async def test_p3_bed_leave_requires_capacity_without_consuming_report(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    backend, properties, mtu, capacity, limiting_value,
):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak_esphome.backend.client import ESPHomeClient
    from dbus_fast import Message
    from dbus_fast.constants import MessageType
    from homeassistant.helpers import device_registry as dr

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    proxy = None
    native_write = None
    if backend == "proxy":
        proxy = object.__new__(ESPHomeClient)
        proxy._mtu = mtu
        type(client).mtu_size = PropertyMock(side_effect=lambda: proxy.mtu_size)
        client._backend = proxy
    else:
        native_write = AsyncMock(return_value=Message(message_type=MessageType.METHOD_RETURN, reply_serial=1))
        client._backend = Mock(spec=BleakClientBlueZDBus, _mtu_size=None, _bus=SimpleNamespace(call=native_write))
        client.mtu_size = mtu
    entry = await _setup_native_pro(hass, client, "p3", ["head"], write_properties=properties)
    controller = entry_runtime(hass, entry.entry_id).controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    writer = client.services.get_characteristic(app.NORDIC_0001.write_uuid)
    writer.max_write_without_response_size = capacity
    if native_write is not None:
        writer.obj = (_P3_BLUEZ_WRITER_PATH,)
    char, receive = client.start_notify.await_args.args
    reply = bytearray(_P3_CONFIGURATION)
    reply[5] = 0x14
    receive(char, reply)
    await controller._recording_query
    client.write_gatt_char.reset_mock()
    if native_write is not None:
        assert native_write.await_args.args[0].body[0] == b"610473653D3F46"
        native_write.reset_mock()

    async def apply():
        await hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_apply_bed_leave", {
                "device_id": device.id, "queen": _P3_QUEEN, "king": _P3_KING, "confirmed": True,
            }, blocking=True,
        )

    with pytest.raises(ServiceValidationError) as raised:
        await apply()
    assert raised.value.translation_key == "sleep_assist_pro_setting_write_capacity"
    client.write_gatt_char.assert_not_awaited()
    if native_write is not None:
        native_write.assert_not_awaited()
    if limiting_value == "mtu":
        assert proxy is not None
        proxy._mtu = 41
    else:
        writer.max_write_without_response_size = 38
    await apply()
    frame = b"741311223344556677888899AABBCCDDEEFFF8"
    if native_write is not None:
        native_write.assert_awaited_once()
        payload, flags = native_write.await_args.args[0].body
        assert payload == frame and flags["type"].value == "request"
        client.write_gatt_char.assert_not_awaited()
    else:
        client.write_gatt_char.assert_awaited_once_with(writer, frame, response="write" in properties)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_p3_bed_leave_does_not_retry_an_uncertain_submission():
    controller, _, client, _ = connected(selected("p3", ["head"]), (app.NORDIC_0001,))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    reply = bytearray(_P3_CONFIGURATION)
    reply[5] = 0x14
    controller._receive(bytes(reply))
    client.write_gatt_char.side_effect = BleakError("Uncertain delivery")

    with pytest.raises(BleakError, match="Uncertain delivery"):
        await controller.apply_bed_leave(_P3_QUEEN, _P3_KING, confirmed=True)
    client.write_gatt_char.assert_awaited_once()
    assert client.write_gatt_char.await_args.args[1] == b"741311223344556677888899AABBCCDDEEFFF8"

    with virtual_clock(), pytest.raises(ServiceValidationError, match="current sleep settings"):
        await controller.apply_bed_leave(_P3_QUEEN, _P3_KING, confirmed=True)
    assert client.write_gatt_char.await_count == 1


@pytest.mark.parametrize("settlement", ["uncertain", "timeout", "success", "replaced"])
async def test_p3_bed_leave_fences_reports_at_backend_completion(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, settlement,
):
    from homeassistant.helpers import device_registry as dr

    from custom_components.adjustable_bed.errors import (
        BedCommandFailedError,
        BedCommandTimedOutError,
    )
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    client.mtu_size = 41
    entry = await _setup_native_pro(hass, client, "p3", ["head"])
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    controller = entry_runtime(hass, entry.entry_id).controller
    char, receive = client.start_notify.await_args.args

    async def apply():
        await hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_apply_bed_leave", {
                "device_id": device.id, "queen": _P3_QUEEN, "king": _P3_KING, "confirmed": True,
            }, blocking=True,
        )

    report = bytearray(_P3_CONFIGURATION)
    report[5] = 0x14
    receive(char, report)
    await controller._recording_query
    client.write_gatt_char.reset_mock()
    submitted = asyncio.Event()
    settle = asyncio.Event()
    frame = b"741311223344556677888899AABBCCDDEEFFF8"

    async def write(_char, payload, *, response):
        if payload == frame:
            submitted.set()
            await settle.wait()
            if settlement != "success":
                raise BleakError("Uncertain delivery")

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        apply_task = asyncio.create_task(apply())
        await asyncio.wait_for(submitted.wait(), 1)
        receive(char, report)
        if settlement == "replaced":
            await controller.stop_notify()
            await controller.start_notify()
            replacement_char, replacement_receive = client.start_notify.await_args.args
            replacement_receive(replacement_char, report)
        if settlement != "timeout":
            settle.set()
        if settlement == "success":
            await apply_task
        elif settlement == "timeout":
            with pytest.raises(BedCommandTimedOutError):
                await apply_task
        else:
            with pytest.raises(BedCommandFailedError, match="Uncertain delivery"):
                await apply_task
        client.write_gatt_char.side_effect = None

        if settlement in ("uncertain", "timeout"):
            with pytest.raises(ServiceValidationError, match="current sleep settings"):
                await apply()
            assert [call.args[1] for call in client.write_gatt_char.await_args_list].count(frame) == 1
            receive(char, report)

        await apply()
    assert [call.args[1] for call in client.write_gatt_char.await_args_list].count(frame) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_p3_calibration_surfaces_bluez_busy_without_a_second_submission(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast import Message
    from dbus_fast.constants import MessageType
    from homeassistant.helpers import device_registry as dr

    from custom_components.adjustable_bed.errors import BedCommandFailedError
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    backend = Mock(spec=BleakClientBlueZDBus, is_connected=True, _mtu_size=None)
    replies = [
        Message(message_type=MessageType.ERROR, reply_serial=1, error_name="org.bluez.Error.InProgress"),
        Message(message_type=MessageType.METHOD_RETURN, reply_serial=1),
    ]
    entry = await _setup_native_pro(hass, client, "p3", ["head"])
    controller = entry_runtime(hass, entry.entry_id).controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    writer = client.services.get_characteristic(app.NORDIC_0001.write_uuid)
    writer.obj = (_P3_BLUEZ_WRITER_PATH,)
    char, receive = client.start_notify.await_args.args
    receive(char, bytearray(_P3_CONFIGURATION))
    await controller._recording_query
    backend._bus = SimpleNamespace(call=AsyncMock(side_effect=replies))
    client._backend = backend

    async def write(characteristic, payload, *, response):
        # Use Bleak's actual BlueZ loop if the controller calls the ordinary API.
        await BleakClientBlueZDBus.write_gatt_char(backend, characteristic, payload, response)

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(BedCommandFailedError, match="InProgress"):
        await hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_apply_sleep_gain",
            {"device_id": device.id, "gain": "1b", "confirmed": True}, blocking=True,
        )
    backend._bus.call.assert_awaited_once()
    assert backend._bus.call.await_args.args[0].body[0] == b"75041B001B0050"
    backend._bus.call.reset_mock()
    backend._bus.call.side_effect = replies
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_anti_snore_hours",
            {"device_id": device.id, "start_hour": 6, "end_hour": 21}, blocking=True,
        )
    assert [call.args[0].body[0] for call in backend._bus.call.await_args_list] == [
        b"7A0606000015000064", b"7A0606000015000064",
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_p3_recording_actions_and_refresh_button_use_a_subscribed_link(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", ["head"])
    registry = er.async_get(hass)
    refresh = registry.async_get_entity_id(
        "button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_refresh_recording",
    )
    registry.async_update_entity(refresh, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    controller = entry_runtime(hass, entry.entry_id).controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    char, receive = client.start_notify.await_args.args

    async def recording(enabled, **fields):
        await hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_set_sleep_recording",
            {"device_id": device.id, "enabled": enabled, **fields}, blocking=True,
        )

    with virtual_clock() as clock:
        writes = []
        def sent(characteristic, payload, *, response):
            assert characteristic.uuid == app.NORDIC_0001.write_uuid and response
            writes.append((round(clock.time() * 1000), payload))

        client.write_gatt_char.side_effect = sent
        with pytest.raises(ServiceValidationError) as error:
            await recording(False)
        assert error.value.translation_key == "confirmation_required"
        with pytest.raises(vol.Invalid):
            await recording(True, side="left")
        with pytest.raises(vol.Invalid):
            await recording(2)
        assert writes == []
        started = round(clock.time() * 1000)
        await recording(True)
        assert writes == [(started + 300, b"600473653D0185")]
        await recording(False, confirmed=True)
        assert writes[-1] == (started + 600, b"600473653D0086")
        await controller._recording_followup
        assert writes[-1] == (started + 10700, b"610473653D3F46")

        started = round(clock.time() * 1000)
        await hass.services.async_call("button", "press", {"entity_id": refresh}, blocking=True)
        assert writes[-1] == (started + 2000, b"610473653D3F46")
        started = round(clock.time() * 1000)
        receive(char, bytearray(_P3_CONFIGURATION))
        await controller._recording_query
        assert writes[-1] == (started, b"610473653D3F46")
        previous = writes[:]
        receive(char, bytearray(_P3_CONFIGURATION))
        assert controller._recording_query is None
        assert writes == previous

        await recording(False, confirmed=True)
        pending = controller._recording_followup
        await controller.stop_notify()
        await asyncio.gather(pending, return_exceptions=True)
        assert pending.cancelled()
        assert writes[-1][1] == b"600473653D0086"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("interruption", ["stop", "cancel", "replace", "none"])
async def test_p3_recording_bluez_retries_require_the_original_admission(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    enabled, interruption,
):
    from dbus_fast import Message
    from dbus_fast.constants import MessageType
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    properties = ("write",) if enabled else ("write-without-response",)
    entry = await _setup_native_pro(hass, client, "p3", ["head"], write_properties=properties)
    runtime = entry_runtime(hass, entry.entry_id)
    controller = runtime.controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    stop = er.async_get(hass).async_get_entity_id("button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_stop")
    frame = b"600473653D0185" if enabled else b"600473653D0086"
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    first_attempt = asyncio.Event()
    attempts = []

    async def wire(message):
        payload, flags = message.body
        attempts.append(payload)
        assert flags["type"].value == ("request" if enabled else "command")
        if len(attempts) == 1:
            first_attempt.set()
            return Message(message_type=MessageType.ERROR, reply_serial=1, error_name="org.bluez.Error.InProgress")
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    _p3_mock_native_bluez(client, wire)
    epoch = runtime.stop_epoch
    with virtual_clock() as clock:
        started = clock.time()
        job = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_set_sleep_recording",
            {"device_id": device.id, "enabled": enabled, "confirmed": True}, blocking=True,
        ))
        await asyncio.wait_for(first_attempt.wait(), 1)
        await asyncio.sleep(0.001)
        assert attempts == [frame] and not job.done()
        if interruption == "stop":
            await hass.services.async_call("button", "press", {"entity_id": stop}, blocking=True)
            assert runtime.stop_epoch > epoch
        elif interruption == "cancel":
            job.cancel()
        elif interruption == "replace":
            await controller.stop_notify()
            await controller.start_notify()

        if interruption == "none":
            await job
            assert attempts == [frame, frame]
            assert clock.time() - started == pytest.approx(0.31)
        else:
            await asyncio.gather(job, return_exceptions=True)
            assert attempts == ([frame, neutral] if interruption == "stop" else [frame])
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("source", ["configuration", "off_followup", "button"])
@pytest.mark.parametrize("interruption", ["stop", "cancel", "replace", "none"])
async def test_p3_recording_queries_recheck_native_bluez_retry_admission(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    source, interruption,
):
    from dbus_fast import Message
    from dbus_fast.constants import MessageType
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    response = source != "off_followup"
    entry = await _setup_native_pro(
        hass, client, "p3", ["head"], write_properties=("write" if response else "write-without-response",),
    )
    registry = er.async_get(hass)
    stop = registry.async_get_entity_id("button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_stop")
    refresh = registry.async_get_entity_id(
        "button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_refresh_recording",
    )
    if source == "button":
        registry.async_update_entity(refresh, disabled_by=None)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    controller = runtime.controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    char, receive = client.start_notify.await_args.args
    first_query = asyncio.Event()
    query = b"610473653D3F46"
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    writes = []
    query_times = []

    with virtual_clock() as clock:
        async def wire(message):
            payload, flags = message.body
            writes.append(payload)
            if payload == query:
                assert flags["type"].value == ("request" if response else "command")
                query_times.append(clock.time())
                if len(query_times) == 1:
                    first_query.set()
                if len(query_times) == 1 or interruption != "none":
                    return Message(
                        message_type=MessageType.ERROR, reply_serial=1, error_name="org.bluez.Error.InProgress",
                    )
                receive(char, _p3_recording(0))
            return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

        _p3_mock_native_bluez(client, wire)
        if source == "configuration":
            receive(char, bytearray(_P3_CONFIGURATION))
            job = controller._recording_query
        elif source == "off_followup":
            await hass.services.async_call(
                const.DOMAIN, "sleep_assist_pro_set_sleep_recording",
                {"device_id": device.id, "enabled": False, "confirmed": True}, blocking=True,
            )
            assert writes == [b"600473653D0086"]
            writes.clear()
            job = controller._recording_followup
        else:
            job = asyncio.create_task(hass.services.async_call(
                "button", "press", {"entity_id": refresh}, blocking=True,
            ))

        assert job is not None
        await asyncio.wait_for(first_query.wait(), 11)
        await asyncio.sleep(0.001)
        assert writes == [query] and not job.done()
        if interruption == "stop":
            epoch = runtime.stop_epoch
            await hass.services.async_call("button", "press", {"entity_id": stop}, blocking=True)
            assert runtime.stop_epoch > epoch
        elif interruption == "cancel":
            job.cancel()
        elif interruption == "replace":
            await controller.stop_notify()
            await controller.start_notify()
            assert client.start_notify.await_args.args[1] is not receive

        if interruption == "none":
            await job
            assert writes == [query, query]
            assert query_times[1] - query_times[0] == pytest.approx(0.01)
        else:
            await asyncio.gather(job, return_exceptions=True)
            assert len(query_times) == 1
            assert writes == ([query, neutral] if interruption == "stop" else [query])
            assert clock.time() - query_times[0] <= 0.011
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("source", "stop_timing", "stop_count"), [
    ("configuration", "pending", 1), ("off_followup", "pending", 1), ("button", "pending", 1),
    ("configuration", "before_lock", 1), ("off_followup", "before_lock", 1),
    ("configuration", "before_lock", 2), ("off_followup", "before_lock", 2),
    ("configuration", "queued", 1), ("off_followup", "queued", 1),
    ("configuration", "cancel", 1), ("off_followup", "cancel", 1),
])
async def test_p3_recording_query_yields_to_admitted_stop(
    hass, mock_coordinator_connected, mock_bleak_client, mock_establish_connection, enable_custom_integrations,
    source, stop_timing, stop_count,
):
    from dbus_fast import Message
    from dbus_fast.constants import MessageType
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    entry = await _setup_native_pro(
        hass, client, "p3", ["head"], saved={const.CONF_IDLE_DISCONNECT_SECONDS: 12},
    )
    registry = er.async_get(hass)
    refresh = registry.async_get_entity_id(
        "button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_refresh_recording",
    )
    recording = registry.async_get_entity_id(
        "binary_sensor", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_recording",
    )
    registry.async_update_entity(refresh, disabled_by=None)
    registry.async_update_entity(recording, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    controller = coordinator.controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    char, receive = client.start_notify.await_args.args
    connects = mock_establish_connection.await_count
    receive(char, _p3_recording(1))
    assert hass.states.get(recording).state == "on"
    query = b"610473653D3F46"
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    move = bytes.fromhex("aa03000a00040101000000f9f355")
    writes = []
    stop_admitted = asyncio.Event()
    allow_stop = asyncio.Event()
    motion_started = asyncio.Event()
    original_stop = coordinator._async_send_stop_command
    original_query = coordinator.async_execute_controller_query
    stops = []
    stop_settled_at = []

    async def send_stop(*args, **kwargs):
        await allow_stop.wait()
        await original_stop(*args, **kwargs)
        stop_settled_at.append(clock.time())

    def admit_stop():
        stops.append(coordinator.admit_stop_command())
        assert coordinator.command_scheduler.has_pending_stop
        stop_admitted.set()

    async def query_before_lock(*args, **kwargs):
        if stop_timing != "pending" and len(stops) < stop_count:
            if stop_timing in ("queued", "cancel"):
                asyncio.get_running_loop().call_soon(admit_stop)
            else:
                admit_stop()
        return await original_query(*args, **kwargs)

    async def wire(message):
        payload = message.body[0]
        writes.append(payload)
        if payload == move:
            motion_started.set()
        if payload == query:
            if coordinator.command_scheduler.has_pending_stop:
                return Message(
                    message_type=MessageType.ERROR, reply_serial=1, error_name="org.bluez.Error.InProgress",
                )
            await asyncio.sleep(0.05)
            receive(char, _p3_recording(0))
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    with (
        virtual_clock() as clock,
        patch.object(hass.loop, "time", clock.time),
        patch.object(hass.loop, "call_later", asyncio.get_running_loop().call_later),
        patch.object(coordinator, "_async_send_stop_command", send_stop),
        patch.object(coordinator, "async_execute_controller_query", query_before_lock),
    ):
        _p3_mock_native_bluez(client, wire)
        motion = None
        if source == "off_followup":
            await hass.services.async_call(
                const.DOMAIN, "sleep_assist_pro_set_sleep_recording",
                {"device_id": device.id, "enabled": False, "confirmed": True}, blocking=True,
            )
            assert writes == [b"600473653D0086"]
            writes.clear()
            await asyncio.sleep(10.09)
        if source == "configuration" or stop_timing in ("queued", "cancel"):
            motion = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "hold_control", {"device_id": device.id, "control": "head_up", "duration": 2},
                blocking=True,
            ))
            await asyncio.wait_for(motion_started.wait(), 1)

        if source == "configuration":
            receive(char, bytearray(_P3_CONFIGURATION))
            job = controller._recording_query
        elif source == "off_followup":
            job = controller._recording_followup
        else:
            job = asyncio.create_task(hass.services.async_call(
                "button", "press", {"entity_id": refresh}, blocking=True,
            ))
        assert job is not None

        if stop_timing == "pending":
            admit_stop()
        await asyncio.wait_for(stop_admitted.wait(), 1)
        await asyncio.sleep(0.02)
        try:
            assert query not in writes
            if stop_timing == "cancel":
                assert job.cancel()
        finally:
            allowed_at = clock.time()
            allow_stop.set()
            await asyncio.wait_for(asyncio.shield(stops[0]), 1)
        assert clock.time() - allowed_at < (0.81 if motion is not None else 0.02)
        if stop_timing == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await job
        else:
            await asyncio.wait_for(job, 3)
        await asyncio.gather(*stops)
        if motion is not None:
            await motion
            assert writes[0] == move
        assert neutral in writes
        if stop_timing == "cancel":
            assert query not in writes
            assert hass.states.get(recording).state == "on"
        else:
            assert len(stops) == stop_count
            assert writes.count(query) == 1
            assert writes[-2:] == [neutral, query]
            assert hass.states.get(recording).state == "off"

        idle_deadline = stop_settled_at[-1] + 12
        if source == "button":
            idle_deadline = clock.time() + 12
        await asyncio.sleep(idle_deadline - clock.time() - 0.01)
        assert client.is_connected
        await asyncio.sleep(0.02)
        assert not client.is_connected
        assert mock_establish_connection.await_count == connects
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("mode", ["idle", "release"])
async def test_p3_off_followup_keeps_the_immediate_configuration_query(
    hass, mock_coordinator_connected, mock_bleak_client, mock_establish_connection, enable_custom_integrations, mode,
):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    entry = await _setup_native_pro(
        hass, client, "p3", ["head"],
        # This helper creates a legacy entry that Home Assistant migrates on setup.
        saved={"disconnect_after_command": mode == "release", const.CONF_IDLE_DISCONNECT_SECONDS: 12},
    )
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id(
        "binary_sensor", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_recording",
    )
    registry.async_update_entity(entity, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry_runtime(hass, entry.entry_id).connection_settings["mode"] == mode
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    char, receive = client.start_notify.await_args.args
    disabling, query = b"600473653D0086", b"610473653D3F46"
    connects = mock_establish_connection.await_count
    receive(char, _p3_recording(1))
    assert hass.states.get(entity).state == "on"

    with (
        virtual_clock() as clock,
        patch.object(hass.loop, "time", clock.time),
        patch.object(hass.loop, "call_later", asyncio.get_running_loop().call_later),
    ):
        writes = []

        def write(_char, payload, *, response):
            writes.append((payload, clock.time()))
            if payload == query:
                receive(char, _p3_recording(0))

        client.write_gatt_char.side_effect = write
        await hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_set_sleep_recording",
            {"device_id": device.id, "enabled": False, "confirmed": True}, blocking=True,
        )
        assert len(writes) == 1 and writes[0][0] == disabling
        off_at = writes[0][1]
        await asyncio.sleep(0.05)
        receive(char, bytearray(_P3_CONFIGURATION))
        await asyncio.sleep(0.05)
        assert [payload for payload, _ in writes] == [disabling, query]
        assert writes[-1][1] - off_at == pytest.approx(0.05)
        assert hass.states.get(entity).state == "off"
        assert hass.states.get(entity).attributes["recording_mode"] == "off"

        if mode == "release":
            await asyncio.sleep(off_at + 1.01 - clock.time())
            assert not client.is_connected
            await asyncio.sleep(10)
            assert [payload for payload, _ in writes] == [disabling, query]
        else:
            await asyncio.sleep(off_at + 10.2 - clock.time())
            assert [payload for payload, _ in writes] == [disabling, query, query]
            assert writes[-1][1] - off_at == pytest.approx(10.1)
            assert client.is_connected
            await asyncio.sleep(off_at + 12.01 - clock.time())
            assert not client.is_connected
        assert mock_establish_connection.await_count == connects
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("selector", [1, 2])
async def test_p3_confirmed_zero_gain_compares_the_reported_byte(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, selector,
):
    from homeassistant.helpers import device_registry as dr

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", ["head"])
    controller = entry_runtime(hass, entry.entry_id).controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    char, receive = client.start_notify.await_args.args
    report = bytearray(_P3_CONFIGURATION)
    report[2:5] = bytes((selector, 0x47, 0) if selector == 1 else (selector, 0, 0x47))
    receive(char, report)
    await controller._recording_query
    client.write_gatt_char.reset_mock()

    async def apply_zero():
        await hass.services.async_call(
            const.DOMAIN, "sleep_assist_pro_apply_sleep_gain",
            {"device_id": device.id, "gain": "00", "confirmed": True}, blocking=True,
        )

    with virtual_clock():
        await apply_zero()
        client.write_gatt_char.assert_not_awaited()

        report[5 - selector] = 0x1A
        receive(char, report)
        await apply_zero()
        client.write_gatt_char.assert_awaited_once()
        assert client.write_gatt_char.await_args.args[1] == b"75040000000086"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("selector", [1, 2])
async def test_p3_profile_gain_and_bed_leave_apply_app_values_to_one_receiver(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, selector,
):
    from homeassistant.helpers import device_registry as dr

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    client = mock_bleak_client
    client.mtu_size = 41
    entry = await _setup_native_pro(hass, client, "p3", ["head"])
    controller = entry_runtime(hass, entry.entry_id).controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    char, receive = client.start_notify.await_args.args
    write = client.write_gatt_char
    write.reset_mock()

    async def apply(action, **data):
        await hass.services.async_call(
            const.DOMAIN, f"sleep_assist_pro_apply_{action}",
            {"device_id": device.id, **data}, blocking=True,
        )

    gain = {"gain": "1A", "confirmed": True}
    leave = {"queen": _P3_QUEEN, "king": _P3_KING, "confirmed": True}
    for action, fields in [("sleep_gain", gain), ("bed_leave", leave)]:
        with pytest.raises(ServiceValidationError) as error:
            await apply(action, **(fields | {"confirmed": False}))
        assert error.value.translation_key == "confirmation_required"
        with virtual_clock(), pytest.raises(ServiceValidationError) as error:
            await apply(action, **fields)
        assert error.value.translation_key == "sleep_assist_pro_sleep_configuration_unavailable"

    write.assert_not_awaited()
    reply = bytearray(_P3_CONFIGURATION)
    reply[2:5] = bytes((selector, 0, 0x23) if selector == 2 else (selector, 0x23, 0))
    reply[5] = 0x14
    receive(char, reply)
    await controller._recording_query
    write.reset_mock()
    with virtual_clock() as clock:
        ticks = []
        write.side_effect = lambda *_args, **_kwargs: ticks.append(clock.time())
        start = clock.time()
        await apply("sleep_gain", **gain)
        assert ticks[0] - start == pytest.approx(0.1)
    write.assert_awaited_once()
    assert write.await_args.args[0].uuid == app.NORDIC_0001.write_uuid
    assert write.await_args.args[1] == b"75041A001A0052"

    # GATT delivery does not refresh the receiver snapshot or imply readback.
    write.reset_mock()
    with virtual_clock(), pytest.raises(ServiceValidationError, match="current sleep settings"):
        await apply("bed_leave", **leave)
    write.assert_not_awaited()
    receive(char, reply)
    await apply("bed_leave", **leave)
    write.assert_awaited_once()
    assert write.await_args.args[1] == b"741311223344556677888899AABBCCDDEEFFF8"

    write.reset_mock()
    reply = bytearray(_P3_CONFIGURATION)
    reply[2:5] = bytes((selector, 0x1A, 0x1A))
    receive(char, reply)
    await apply("sleep_gain", **gain)
    await apply("bed_leave", **(leave | {"king": _P3_KING.upper()}))
    write.assert_not_awaited()
    for action, fields in [
        ("sleep_gain", gain | {"gain": "0"}),
        ("bed_leave", leave | {"queen": "1" * 15 + " "}),
    ]:
        with pytest.raises(vol.Invalid):
            await apply(action, **fields)
    with pytest.raises(ServiceValidationError, match="empty calibration"):
        await apply("bed_leave", **(leave | {"queen": "0" * 16}))
    reply[13:21] = bytes(8)
    reply[2] = 3
    receive(char, reply)
    for action, fields in [("sleep_gain", gain), ("bed_leave", leave)]:
        with pytest.raises(ServiceValidationError, match="current sleep settings"):
            await apply(action, **fields)
    write.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("change", ["stop", "different_report", "replace"])
async def test_p3_gain_holds_back_an_unsubmitted_write(change):
    controller, coordinator, client, _ = connected(selected("p3", ["head"]), (app.NORDIC_0001,))
    await controller.async_discover_capabilities()
    await controller.start_notify()
    controller._receive(_P3_CONFIGURATION)
    with virtual_clock():
        async def interrupt():
            await asyncio.sleep(0.05)
            if change == "stop":
                coordinator.cancel_command.set()
            elif change == "replace":
                await controller.stop_notify()
                await controller.start_notify()
            else:
                report = bytearray(_P3_CONFIGURATION)
                report[2] = 1
                controller._receive(bytes(report))

        interrupter = asyncio.create_task(interrupt())
        expected = {
            "stop": asyncio.CancelledError, "replace": BedNotConnectedError,
            "different_report": ServiceValidationError,
        }[change]
        with pytest.raises(expected):
            await controller.apply_sleep_gain("1b", confirmed=True)
        await interrupter
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("layout", ("single", "split"))
async def test_p5_live_sleep_readings_share_the_existing_ha_link(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, caplog, layout,
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    result = await start_new_bed(flow, "typed", const.BED_TYPE_SLEEP_ASSIST_PRO, "AA:BB:CC:DD:EE:FF")
    assert suggested(result, app.CONF_SLEEP_LAYOUT) == "off"
    result = await flow.async_step_profile_questions({
        const.CONF_BLE_DEVICE_NAME: "KSSLBED_TEST",
        app.CONF_CONTROLS: ["head", "massage_timer"],
        const.CONF_HAS_LIGHT: True,
        app.CONF_SLEEP_LAYOUT: layout,
    })
    assert (await finish_new_bed(flow, result))["type"] == "create_entry"
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[app.CONF_SLEEP_LAYOUT] == layout

    entry = await _setup_native_pro(hass, mock_bleak_client, "p5", [], saved=saved)
    runtime = entry_runtime(hass, entry.entry_id)
    controller = runtime.controller
    assert isinstance(controller, SleepAssistProController)
    raw_trace = Mock()
    controller.set_raw_notify_callback(raw_trace)
    caplog.set_level(logging.DEBUG, logger="custom_components.adjustable_bed")
    subscription = mock_bleak_client.start_notify
    assert subscription.await_count == 1
    char, receive = subscription.await_args.args
    assert char.uuid == "0000ff02-0000-1000-8000-00805f9b34fb"
    writer = mock_bleak_client.write_gatt_char
    stream = b"".join(call.args[1] for call in writer.await_args_list)
    assert json.loads(stream)["cmd"] == "AA00030002XXXX"
    startup_writes = writer.await_count

    entities = {
        (row.domain, row.unique_id.split("_", 1)[1]): row.entity_id
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    values = ("heart_rate", "breathing_rate", "body_movement_count")
    sides = ("left_", "right_") if layout == "split" else ("",)
    assert {key for domain, key in entities if domain == "sensor" and key.endswith(values)} == {
        f"sleep_assist_pro_{side}{value}" for side in sides for value in values
    }

    def state(side: str) -> tuple[str, ...]:
        return tuple(
            hass.states.get(entities["sensor", f"sleep_assist_pro_{side}{value}"]).state
            for value in values
        )

    def notify(payload: bytes) -> None:
        receive(char, bytearray(payload))

    hidden = ("unknown",) * 3
    prefix = b'{"id":"kSsLbEd03-LAB",' if layout == "split" else b"{"
    reading = prefix + b'"data":{"heart":63,"breath":15,"status":[2,1,0]}}'
    right = b'{"id":"KSSLBED06-LAB","data":{"heart":52,"breath":9,"status":[2]}}'
    malformed = prefix + b'"data":{"heart":"sleep-secret","breath":99,"status":[2]} }'
    with virtual_clock():
        notify(reading[:23])
        notify(bytes.fromhex(UPDATE["feedback"][0][0]))
        assert hass.states.get(entities["light", "under_bed_lights"]).state == "on"
        assert hass.states.get(entities["sensor", "sleep_assist_pro_massage_timer"]).state == "10"
        notify(reading[23:] + (right if layout == "split" else b""))
        await asyncio.sleep(0.9)
        assert state(sides[0]) == hidden
        await asyncio.sleep(0.2)
        assert state(sides[0]) == ("63", "15", "1")
        if layout == "split":
            assert state("right_") == ("52", "9", "1")
            for identifier in (b"", b'"id":"KSSLBED09-LAB",'):
                notify(b"{" + identifier + b'"data":{"heart":99,"breath":99,"status":[2]}}')
        notify(malformed)
        await asyncio.sleep(1)
        assert state(sides[0]) == hidden
        await asyncio.sleep(1)
        assert state(sides[0]) == ("63", "15", "1")
        if layout == "split":
            assert state("right_") == ("52", "9", "1")
            await asyncio.sleep(8.1)
            assert state("right_") == hidden
            assert state(sides[0]) == ("63", "15", "1")
        await asyncio.sleep(10)
        assert state(sides[0]) == hidden

        replacement = prefix + b'"data":{"heart":71,"breath":12,"status":[2,2]}}'
        notify(reading)
        # Repeated fresh reports must not push the next display tick back forever.
        for _ in range(4):
            await asyncio.sleep(0.24)
            notify(replacement)
        assert state(sides[0]) == hidden
        await asyncio.sleep(0.14)
        assert state(sides[0]) == ("71", "12", "2")
        notify(reading[:23])
        await runtime.async_disconnect()
        assert state(sides[0]) == hidden
        notify(reading[23:])
        notify(replacement)
        await asyncio.sleep(2.1)
        assert state(sides[0]) == hidden

    assert writer.await_count == startup_writes
    assert await runtime.async_ensure_connected()
    assert subscription.await_count == 2
    current_char, current_receive = subscription.await_args.args
    assert current_receive is not receive
    with virtual_clock():
        current_receive(current_char, bytearray(reading[23:]))
        notify(replacement)
        await asyncio.sleep(1.1)
        assert state(sides[0]) == hidden
        current_receive(current_char, bytearray(reading))
        await asyncio.sleep(1.1)
        assert state(sides[0]) == ("63", "15", "1")
    raw_trace.assert_not_called()
    assert "sleep-secret" not in caplog.text
    assert malformed.hex() not in caplog.text
    assert not any(key.endswith(values) for key in controller.protocol_diagnostics)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("device", ["KSPSBED_TEST", "KSSLBED_TEST"])
async def test_p5_ff02_stale_fragments_never_publish_across_expiry(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, device,
):
    from homeassistant.helpers import entity_registry as er

    entry = await _setup_native_pro(hass, mock_bleak_client, "p5", ["head"], saved={
        const.CONF_BLE_DEVICE_NAME: device,
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
        app.CONF_SLEEP_LAYOUT: "single",
    })
    registry = er.async_get(hass)
    measures = ("heart_rate", "breathing_rate", "body_movement_count")
    entities = [
        registry.async_get_entity_id(
            "sensor", const.DOMAIN, f"AA:BB:CC:DD:EE:FF_sleep_assist_pro_{measure}"
        )
        for measure in measures
    ]
    assert all(entities)

    def state() -> tuple[str, ...]:
        return tuple(hass.states.get(entity).state for entity in entities)

    char, receive = mock_bleak_client.start_notify.await_args.args

    def notify(payload: bytes) -> None:
        receive(char, bytearray(payload))

    hidden = ("unknown",) * 3
    first = b'{"data":{"heart":72,"breath":17,"status":[2]}}'
    late = b'{"data":{"heart":93,"breath":17,"status":[2]}}'
    with virtual_clock():
        notify(b'{"data_hex":')
        await asyncio.sleep(1.2)
        notify(first)
        assert state() == hidden
        await asyncio.sleep(1.2)
        notify(first)
        await asyncio.sleep(1.1)
        assert state() == ("72", "17", "1")

        notify(late[:-1])
        await asyncio.sleep(61)
        assert state() == hidden
        notify(late[-1:])
        await asyncio.sleep(1.1)
        assert state() == hidden
        notify(first)
        await asyncio.sleep(1.1)
        assert state() == ("72", "17", "2")
        assert mock_bleak_client.start_notify.await_count == 1
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "services",
    [
        ("000000ee",),
        ("000000ff",),
        ("0000ff12",),
        ("000000ff", "000000ee"),
    ],
)
async def test_raw_address_capture_uses_ff02_owning_service(hass, caplog, services):
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
    from custom_components.adjustable_bed.redaction import REDACTED

    tail = "-0000-1000-8000-00805f9b34fb"
    characteristic = "0000ff02" + tail
    ee00 = "000000ee" + tail
    layout = _tool().FakeServices({
        "services": {service + tail: [characteristic] for service in services},
        "properties": {characteristic: ["read", "notify"]},
    })
    fragments = (b'{"data":{"he', b'art":71,"breath":12,"status":[2]}}')
    rgbw = b"3,19,211,8"  # AR Connect live RGBW report on 00FF/FF02.

    def read(char):
        return bytearray(b"".join(fragments) if char.service_uuid == ee00 else rgbw)

    def subscribe(char, callback):
        for payload in fragments if char.service_uuid == ee00 else (rgbw,):
            callback(char, bytearray(payload))

    runner = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:FF")
    runner._client = SimpleNamespace(
        is_connected=True,
        services=layout,
        read_gatt_char=AsyncMock(side_effect=read),
        start_notify=AsyncMock(side_effect=subscribe),
    )
    with caplog.at_level("DEBUG", logger="custom_components.adjustable_bed.ble_diagnostics"):
        capture = await runner._enumerate_services()
        await runner._subscribe_to_notifications(capture)
        await asyncio.gather(*runner._background_tasks)
    assert [
        (service.uuid, service.characteristics[0].read_result["hex"]) for service in capture
    ] == [
        (service + tail, REDACTED if service == "000000ee" else rgbw.hex()) for service in services
    ]
    assert [item.data_hex for item in runner._notifications] == [
        value
        for service in services
        for value in ([REDACTED] * len(fragments) if service == "000000ee" else [rgbw.hex()])
    ]
    assert list(runner._notification_payloads[characteristic]) == [
        value
        for service in services
        for value in ([bytes(len(fragment)) for fragment in fragments] if service == "000000ee" else [rgbw])
    ]
    assert all(fragment.hex() not in caplog.text for fragment in fragments)


@pytest.mark.parametrize(
    ("owners", "private"),
    [
        ((), True),
        (("0000ff12",), False),
        (("000000ff",), False),
        (("000000ff", "000000ee"), True),
    ],
)
async def test_uuid_only_capture_redacts_ff02_if_ownership_is_unknown(hass, owners, private):
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
    from custom_components.adjustable_bed.redaction import REDACTED

    tail = "-0000-1000-8000-00805f9b34fb"
    characteristic = "0000ff02" + tail
    services = {service + tail: [characteristic] for service in owners}
    services.setdefault("0000ff12" + tail, [])
    runner = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:FF")
    runner._client = SimpleNamespace(services=_tool().FakeServices({"services": services}))
    payload = b"3,19,211,8"
    runner._raw_notify_callback(characteristic, payload)
    await asyncio.gather(*runner._background_tasks)
    assert [item.data_hex for item in runner._notifications] == [
        REDACTED if private else payload.hex()
    ]


@pytest.mark.parametrize("model", _PICKER_DEVICES)
async def test_bundled_model_setup_reaches_every_visible_control(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, model,
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = SimpleNamespace(
        name=_PICKER_DEVICES[model], address="AA:BB:CC:DD:EE:FF", service_uuids=[],
        manufacturer_data={}, service_data={},
    )
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    result = await start_new_bed(flow, "discovered", const.BED_TYPE_SLEEP_ASSIST_PRO)
    assert suggested(result, app.CONF_MODEL) == model
    assert app.CONF_CONTROLS not in shown_markers(result)
    assert app.CONF_RECORDING_SIDE not in shown_markers(result)
    assert app.CONF_CONTROLS in shown_markers(result, **{app.CONF_MODEL: app.CUSTOM_MODEL})
    result = await flow.async_step_profile_questions({app.CONF_MODEL: model})
    result = await finish_new_bed(flow, result)
    assert result["type"] == "create_entry"
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[app.CONF_MODEL] == model
    assert saved[const.CONF_MOTOR_PULSE_DELAY_MS] == 250
    entry = await _setup_native_pro(hass, mock_bleak_client, "p2", [], saved=saved)
    entities = {
        (row.domain, row.unique_id.split("_", 1)[1]): row.entity_id
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    vectors = UPDATE["models"][model]
    assert ("binary_sensor", "sleep_assist_pro_recording") not in entities
    assert ("button", "sleep_assist_pro_refresh_recording") not in entities
    axes = {axis for action in vectors if (axis := action.rsplit("_", 1)[0]) in _PICKER_AXES}
    assert {key for domain, key in entities if domain == "cover"} == {
        _PICKER_AXES[axis] for axis in axes
    }
    assert {key for domain, key in entities if domain == "button"} & set(_PICKER_BUTTONS.values()) == {
        _PICKER_BUTTONS[action] for action in vectors if action in _PICKER_BUTTONS
    }
    assert (("light", "under_bed_lights") in entities) == ("under_bed_light_toggle" in vectors)
    write = mock_bleak_client.write_gatt_char
    with virtual_clock() as clock:
        times = []

        def sent(*_args, **_kwargs):
            times.append(round(clock.time() * 1000))

        write.side_effect = sent
        for action, expected in vectors.items():
            write.reset_mock()
            times.clear()
            if action in _PICKER_BUTTONS:
                domain, service, key = "button", "press", _PICKER_BUTTONS[action]
            else:
                axis, direction = action.rsplit("_", 1)
                domain = "cover"
                service = "open_cover" if direction == "up" else "close_cover"
                key = _PICKER_AXES[axis]
            await hass.services.async_call(
                domain, service, {"entity_id": entities[domain, key]}, blocking=True
            )
            frames = [call.args[1].hex() for call in write.await_args_list]
            assert frames[0] == expected, action
            assert frames[-1] == "00b0", action
            if domain == "cover":
                assert times[1] - times[0] == 250
                assert frames[:-1] == [expected] * (len(times) - 1)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_p5_manual_model_feedback_and_stop(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, monkeypatch,
):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    result = await start_new_bed(flow, "typed", const.BED_TYPE_SLEEP_ASSIST_PRO, "AA:BB:CC:DD:EE:FF")
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({
        app.CONF_MODEL: "76", const.CONF_BLE_DEVICE_NAME: "KSSLBED_TEST",
    })
    result = await finish_new_bed(flow, result)
    assert result["type"] == "create_entry"
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[const.CONF_MOTOR_PULSE_DELAY_MS] == 500

    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.keeson.sleep_assist_pro.time.time",
        lambda: 1700000001,
    )
    write = mock_bleak_client.write_gatt_char
    entry = await _setup_native_pro(hass, mock_bleak_client, "p5", [], saved=saved)
    char, receive = mock_bleak_client.start_notify.call_args.args
    assert char.uuid == "0000ff02-0000-1000-8000-00805f9b34fb"
    assert not mock_bleak_client.start_notify.call_args.kwargs
    query = b'{"cmd":"AA00030002XXXX","id":"KSSLBED_TEST","ts":1700000001,"type":12}'
    stop = b'{"cmd":"AA050300040000","id":"KSSLBED_TEST","ts":1700000001,"type":12}'
    assert b"".join(call.args[1] for call in write.await_args_list) == query

    entities = {
        (row.domain, row.unique_id.split("_", 1)[1]): row.entity_id
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    light = entities["light", "under_bed_lights"]
    timer = entities["sensor", "sleep_assist_pro_massage_timer"]
    assert ("sensor", "sleep_assist_pro_heart_rate") not in entities
    assert ("button", "toggle_light") in entities
    assert ("cover", "head") not in entities
    receive(char, bytearray.fromhex(UPDATE["feedback"][0][0]))
    assert hass.states.get(light).state == "on"
    assert hass.states.get(timer).state == "10"
    receive(char, bytearray(b'{"data_hex":null}'))
    assert hass.states.get(light).state == "on"
    receive(char, bytearray.fromhex(UPDATE["feedback"][1][0]))
    assert hass.states.get(light).state == "off"
    assert hass.states.get(timer).state == "20"

    with virtual_clock() as clock:
        writes = []

        def sent(characteristic, data, *, response):
            assert characteristic.uuid == "0000ff04-0000-1000-8000-00805f9b34fb"
            writes.append((round(clock.time() * 1000), data))

        write.side_effect = sent
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": entities["cover", "lumbar"]}, blocking=True
        )
        packets = {}
        for timestamp, chunk in writes:
            packets[timestamp] = packets.get(timestamp, b"") + chunk
        first, second, *_, last = packets
        assert second - first == 500
        assert last - list(packets)[-2] == 1300
        assert all(
            json.loads(frame)["cmd"] == "AA010805014000000000B94D"
            for frame in list(packets.values())[:-1]
        )
        assert packets[last] == stop

        writes.clear()
        await hass.services.async_call(
            "button", "press", {"entity_id": entities["button", "stop"]}, blocking=True
        )
        assert b"".join(chunk for _, chunk in writes) == stop

        writes.clear()
        (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        started = round(clock.time() * 1000)
        await hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": device.id, "control": "anti_snore", "duration": 0.65},
            blocking=True,
        )
        packets = {}
        for timestamp, chunk in writes:
            offset = timestamp - started
            packets[offset] = packets.get(offset, b"") + chunk
        assert list(packets) == [200, 400, 600, 1450]
        assert {json.loads(packets[t])["cmd"] for t in (200, 400, 600)} == {
            "AA010805010080000000794D",
        }
        assert packets[1450] == query

    refresh = entities["button", "sleep_assist_pro_refresh_status"]
    er.async_get(hass).async_update_entity(refresh, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    writes.clear()
    with virtual_clock() as clock:
        started = round(clock.time() * 1000)
        await hass.services.async_call("button", "press", {"entity_id": refresh}, blocking=True)
        assert writes[0][0] - started == 1300
    assert b"".join(chunk for _, chunk in writes) == query
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("route", "times", "tail"), [
    ("p1", [400, 1300], ["e6fe16000000000005"]),
    ("p2", [400, 1300], ["00b0"]),
    ("p3", [400, 1300, 2500], ["aa03000a00040100000000faf355"] * 2),
    ("p4", [400, 1300, 2500], [
        b'{"cmd":{"key":"00000000","km":1},"code":2,"dvid":"KSWF012345678901"}'.hex(),
        b'{"cmd":"AA00030002XXXX","id":"KSWF012345678901","ts":1700000000,"type":12}'.hex(),
    ]),
    ("p5", [400, 1300, 2500], [
        b'{"cmd":"AA00030002XXXX","id":"kSslBed_test","ts":1700000000,"type":12}'.hex(),
    ] * 2),
])
async def test_delayed_touch_routes_use_independent_followup_schedules(route, times, tail, monkeypatch):
    controller, _, client, _ = connected(selected(route, ["massage_timer"]), app.TRANSPORTS[route][:1])
    await controller.async_discover_capabilities()
    await controller.start_notify()
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.keeson.sleep_assist_pro.time.time",
        lambda: 1700000000,
    )
    button = next(
        spec for spec in controller.controller_button_specs if spec.key == "sleep_assist_pro_massage_timer"
    )
    with virtual_clock() as clock:
        start = clock.time()
        packets = {}

        def sent(char, data, *, response):
            assert char.uuid == app.TRANSPORTS[route][0].write_uuid
            t = round((clock.time() - start) * 1000)
            packets[t] = packets.get(t, b"") + data

        client.write_gatt_char.side_effect = sent
        await button.press_fn(controller)
    assert list(packets) == times
    assert [packet.hex() for packet in list(packets.values())[1:]] == tail


@pytest.mark.parametrize(
    ("service", "fields", "expected"),
    [
        ("timed_flat", {"minutes": 20}, b"7B0706062800800001C8"),
        ("anti_snore_hours", {"start_hour": 6, "end_hour": 21}, b"7A0606000015000064"),
        (
            "anti_snore_parameters",
            {"level": 1, "intensity": 2, "samples": 3, "period": 4, "movement": 5},
            bytes.fromhex("373831353031303230303030303330303030303530303030303030303030303430303633"),
        ),
        (
            "motion_parameters",
            {"lift_time": 40, "lift_speed": 60, "down_time": 1800, "down_speed": 60, "confirmed": True},
            bytes.fromhex("aa0501090028003c08073c4155"),
        ),
    ],
)
@pytest.mark.parametrize("route", ("p3", "p1"))
async def test_settings_actions_use_the_service_registry(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    monkeypatch, service, fields, expected, route,
):
    from homeassistant.helpers import device_registry as dr

    entry = await _setup_native_pro(hass, mock_bleak_client, route, ["head"])
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    now = datetime(2026, 11, 26, 6, 20, tzinfo=UTC)
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: now)
    write = mock_bleak_client.write_gatt_char
    write.reset_mock()

    async def run(data):
        await hass.services.async_call(
            const.DOMAIN, f"sleep_assist_pro_{service}",
            {"device_id": device.id, **data}, blocking=True,
        )

    if route != "p3" and service != "motion_parameters":
        with pytest.raises(ServiceValidationError) as error:
            await run(fields)
        assert error.value.translation_key == "feature_not_supported"
        write.assert_not_awaited()
        return

    if service == "motion_parameters":
        with pytest.raises(ServiceValidationError) as error:
            await run({key: value for key, value in fields.items() if key != "confirmed"})
        assert error.value.translation_key == "confirmation_required"
        write.assert_not_awaited()

    await run(fields)
    characteristic = mock_bleak_client.services.get_characteristic(app.NORDIC_0001.write_uuid)
    assert [(call.args[0], call.args[1]) for call in write.await_args_list] == [
        (characteristic, expected[offset:offset + 20]) for offset in range(0, len(expected), 20)
    ]


@pytest.mark.parametrize("stop_during_read", [False, True])
async def test_public_refresh_presses_queue_and_stop_can_cancel_them(
    hass, mock_coordinator_connected, mock_establish_connection, mock_bleak_client,
    enable_custom_integrations, monkeypatch, stop_during_read,
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.command_scheduler import (
        CommandHandle,
        CommandKind,
        CommandOutcome,
    )
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    entry = await _setup_native_pro(hass, mock_bleak_client, "p3", ["head"])
    registry = er.async_get(hass)
    refresh = registry.async_get_entity_id(
        "button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_refresh_info"
    )
    stop = registry.async_get_entity_id("button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_stop")
    assert refresh is not None and stop is not None
    registry.async_update_entity(refresh, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    connection_attempts = mock_establish_connection.await_count
    char, receive = mock_bleak_client.start_notify.call_args.args
    scheduler = runtime.command_scheduler
    enqueue = scheduler.enqueue
    admitted: asyncio.Queue[CommandHandle] = asyncio.Queue()
    writes: asyncio.Queue[bytes] = asyncio.Queue()

    async def record_admission(intent, **kwargs):
        handle = await enqueue(intent, **kwargs)
        admitted.put_nowait(handle)
        return handle

    monkeypatch.setattr(scheduler, "enqueue", record_admission)
    mock_bleak_client.write_gatt_char.side_effect = (
        lambda _char, data, *, response: writes.put_nowait(data)
    )

    async def press(entity_id):
        await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)

    empty = bytearray.fromhex(FIXTURE["alarm_replies"]["empty"])
    query = bytes.fromhex(FIXTURE["startup_queries"]["alarm"])
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    with virtual_clock() as clock:
        async with asyncio.TaskGroup() as presses:
            presses.create_task(press(refresh))
            first = await admitted.get()
            assert await writes.get() == query
            presses.create_task(press(refresh))
            second = await admitted.get()

            assert first.intent.kind is second.intent.kind is CommandKind.INSPECTION
            assert scheduler.active is first and scheduler.has_pending
            assert not first.context.cancel_event.is_set()
            assert writes.empty()
            if stop_during_read:
                started = clock.time()
                await press(stop)
                assert clock.time() == started
                assert await writes.get() == neutral
            else:
                for _ in range(6):
                    receive(char, empty)
                assert await writes.get() == query
                for _ in range(6):
                    receive(char, empty)

    expected = CommandOutcome.STOPPED if stop_during_read else CommandOutcome.COMPLETED
    assert first.outcome is second.outcome is expected
    assert writes.empty() and not scheduler.has_pending
    assert mock_establish_connection.await_count == connection_attempts
    diagnostics = runtime.controller.protocol_diagnostics
    if stop_during_read:
        assert "legacy_alarm_records" not in diagnostics
    else:
        assert diagnostics["legacy_alarm_records"] == [None] * 6
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("ergosportive", [False, True])
async def test_public_stop_reconnects_without_optional_probes(
    hass, mock_coordinator_connected, mock_establish_connection, mock_bleak_client,
    enable_custom_integrations, ergosportive,
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    entry = await _setup_native_pro(
        hass, mock_bleak_client, "p3", ["head", "dimmer"] if ergosportive else ["head"],
        light=ergosportive, name="ErgoSportive" if ergosportive else "",
    )
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    assert await runtime.async_disconnect()

    registry = er.async_get(hass)
    stop = registry.async_get_entity_id("button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_stop")
    assert stop is not None
    refresh = registry.async_get_entity_id(
        "button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_refresh_info"
    )
    assert refresh is not None and registry.async_get(refresh).disabled
    attempts = mock_establish_connection.await_count
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    timeline = []

    with virtual_clock() as clock:
        async def subscribe(_characteristic, _callback):
            timeline.append((clock.time(), None))

        async def written(_characteristic, data, *, response):
            timeline.append((clock.time(), data))
            if data != neutral:
                await asyncio.Future()

        mock_bleak_client.start_notify.side_effect = subscribe
        mock_bleak_client.write_gatt_char.side_effect = written
        await hass.services.async_call("button", "press", {"entity_id": stop}, blocking=True)

    assert mock_establish_connection.await_count == attempts + 1
    assert timeline == [(timeline[0][0], None), (timeline[0][0], neutral)]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("stall_cleanup", [False, True])
async def test_public_stop_regains_lane_after_stalled_gatt(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, stall_cleanup
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.errors import BedCommandTimedOutError

    entry = await _setup_native_pro(hass, mock_bleak_client, "p4", ["head"])
    registry = er.async_get(hass)
    cover = registry.async_get_entity_id("cover", const.DOMAIN, "AA:BB:CC:DD:EE:FF_back")
    stop = registry.async_get_entity_id("button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_stop")
    assert cover is not None and stop is not None

    writes = []
    cancelled_at = []
    movement_admitted = asyncio.Event()
    with virtual_clock() as clock:

        async def write(char, data, *, response):
            index = len(writes)
            writes.append((char, data))
            movement_admitted.set()
            if index == 0 or (index == 1 and stall_cleanup):
                try:
                    # A cancellable backend retry that outlasts the command's budget.
                    await asyncio.sleep(30)
                except asyncio.CancelledError:
                    cancelled_at.append(clock.time() - started)
                    raise

        mock_bleak_client.write_gatt_char.side_effect = write
        started = clock.time()
        move = asyncio.create_task(
            hass.services.async_call("cover", "open_cover", {"entity_id": cover}, blocking=True)
        )
        await movement_admitted.wait()
        await hass.services.async_call("button", "press", {"entity_id": stop}, blocking=True)
        assert clock.time() - started == pytest.approx(10.8 if stall_cleanup else 5.8)
        with pytest.raises(BedCommandTimedOutError):
            await move

    release = sleep_assist_pro.release("p4", DEVICES["p4"])
    assert release is not None
    char = mock_bleak_client.services.get_characteristic(app.A00A.write_uuid)
    expected_movement = sleep_assist_pro.key("p4", 1, DEVICES["p4"])[:20]
    assert all(wrote_char is char for wrote_char, _ in writes)
    assert writes[0][1] == expected_movement
    assert b"".join(payload for _, payload in writes[1:]) == (
        (release[:20] if stall_cleanup else b"") + release
    )
    assert cancelled_at == pytest.approx([5.0, 10.8] if stall_cleanup else [5.0])
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_native_rgb_and_brightness_only_clamp_to_ergo_sportive_minimum(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    entry = await _setup_native_pro(
        hass, mock_bleak_client, "p3", ["rgb", "dimmer"], light=True, name="ErgoSportive"
    )
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    light = next(row.entity_id for row in entities if row.domain == "light")
    char, receive = mock_bleak_client.start_notify.call_args.args
    frame = bytearray(19)
    frame[0], frame[14] = 0xDD, 0x40
    receive(char, frame)
    assert hass.states.get(light).state == "on"

    controller = entry_runtime(hass, entry.entry_id).controller
    assert isinstance(controller, SleepAssistProController)
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await controller.set_light_color_with_level((254, 253, 252), 12)
    mock_bleak_client.write_gatt_char.assert_not_awaited()

    with virtual_clock():
        await hass.services.async_call(
            "light",
            "turn_on",
            {
                "entity_id": light,
                "rgb_color": (254, 253, 252),
                "brightness": 10,
            },
            blocking=True,
        )
        await hass.services.async_call(
            "light",
            "turn_on",
            {
                "entity_id": light,
                "brightness": 1,
            },
            blocking=True,
        )
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        bytes.fromhex("aa010010000a01000000000101bb01020331ef55"),
        sleep_assistant.light(13, query=False),
        sleep_assist_pro.release("p3"),
        sleep_assistant.light(13, query=False),
        sleep_assist_pro.release("p3"),
    ]
    assert hass.states.get(light).attributes["brightness"] == 13
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_pairing_menus_and_combine_repair_exclude_standalone_only_pro(hass):
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.const import CONF_ADDRESS
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.repairs import CombineBedsRepairFlow

    entries = []
    for address in ("AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            unique_id=address,
            state=ConfigEntryState.LOADED,
            data={CONF_ADDRESS: address, const.CONF_BED_TYPE: const.BED_TYPE_SLEEP_ASSIST_PRO},
        )
        entry.add_to_hass(hass)
        entries.append(entry)
    menu = await hass.config_entries.options.async_init(entries[0].entry_id)
    assert "pair_sides" not in menu["menu_options"]

    config_flow = AdjustableBedConfigFlow()
    config_flow.hass = hass
    assert (await config_flow.async_step_pair_beds())["reason"] == "not_enough_beds"

    repair_flow = CombineBedsRepairFlow()
    repair_flow.hass = hass
    result = await repair_flow.async_step_init()
    assert result["reason"] == "not_enough_beds"


@pytest.mark.parametrize("mode", [const.PAIR_MODE_SINGLE_ADDRESS, const.PAIR_MODE_SEPARATE_ADDRESS])
async def test_persisted_pro_pair_fails_before_ble_or_registry_setup(
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_establish_connection,
    mode,
    caplog,
):
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.const import CONF_ADDRESS
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.pairing import (
        build_pair_entry_data,
        build_single_address_pair_entry_data,
    )

    data = {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:01",
        const.CONF_BED_TYPE: const.BED_TYPE_KEESON,
        const.CONF_PROTOCOL_VARIANT: const.KEESON_VARIANT_BASE,
    }
    if mode == const.PAIR_MODE_SINGLE_ADDRESS:
        pair = build_single_address_pair_entry_data(data, name="Paired")
        pair[const.CONF_BED_TYPE] = const.BED_TYPE_SLEEP_ASSIST_PRO
    else:
        pair = build_pair_entry_data(
            data, {**data, CONF_ADDRESS: "AA:BB:CC:DD:EE:02"}, name="Paired"
        )
        pair[const.CONF_PAIR_CHILDREN][1][const.CONF_BED_TYPE] = const.BED_TYPE_SLEEP_ASSIST_PRO
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Paired",
        unique_id=pair[const.CONF_PAIR_ID],
        data=pair,
        version=5,
    )
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert "Sleep Assist Pro beds must be set up as standalone entries." in caplog.text
    mock_establish_connection.assert_not_awaited()
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
