"""Literal vectors and controller behavior for the four Jerome's Adjustable Base models."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.alarm import WEEKDAYS, AlarmRequest
from custom_components.adjustable_bed.beds.richmat import jerome_adjustable_base as bed
from custom_components.adjustable_bed.beds.richmat.jerome_alarm import RepeatAlarm
from custom_components.adjustable_bed.beds.richmat.jerome_diagnostics import decode_reports
from custom_components.adjustable_bed.beds.richmat_app import protocol
from custom_components.adjustable_bed.beds.richmat_app.receive import EXACT, FrameBuffer
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.command_scheduler import Delivery, delivered
from custom_components.adjustable_bed.profiles import jerome_adjustable_base as p
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import state_writer

VECTORS = json.loads((Path(__file__).parent / "fixtures/jerome_adjustable_base.json").read_text())
UPDATE = json.loads((Path(__file__).parent / "fixtures/jerome_adjustable_base_104.json").read_text())
NOW = datetime(2026, 11, 26, 23, 59, 5, tzinfo=UTC)
DAY_NAMES = {day[:3].title(): day for day in WEEKDAYS}

ACTIONS = {
    **{
        f"{name} {direction}": code
        for motor, name in zip(p.MOTORS, ("Head", "Foot", "Head and foot", "Restored lumbar"), strict=True)
        for direction, code in zip(("up", "down"), p.MOTORS[motor], strict=True)
    },
    **{
        f"{'Restored ' if key == 'memory_3' else ''}{name} {gesture}": code
        for key, name in bed.PRESET_NAMES.items()
        for gesture, code in zip(("recall", "program"), p.PRESETS[key], strict=True)
    },
    "Flat": p.FLAT,
    "Head massage intensity step up": p.MASSAGE["Head massage intensity up"],
    "Foot massage intensity step up": p.MASSAGE["Foot massage intensity up"],
    "Massage pattern step": p.MASSAGE["Next massage pattern"],
    "Massage off": p.PRODUCTS["JERN"].massage["Massage off"],
    "Restored S375 massage off": p.RESTORED_PRODUCTS["restored_s375"].massage["Massage off"],
    **{f"Massage {time} minutes": code for time, code in p.MASSAGE_TIMERS.items()},
    "Under-bed light board toggle": p.LIGHT_TOGGLE,
    "Motor STOP on release or cancellation": codec.STOP,
    "Onboarding head up test": p.MOTORS["head"][0],
    "Onboarding head down test": p.MOTORS["head"][1],
    "Onboarding STOP": codec.STOP,
    "Flat 3-second hold": p.FLAT_LONG_PRESS,
}
STARTUP = dict(
    zip(
        ("Exit one-minute mode", "Check clock", "Check light", "Check music"),
        (p.EXIT_MODE, *p.PROBES),
        strict=True,
    )
)


def outbound_cases():
    cases = {}
    for vector in [*VECTORS["outbound"], *UPDATE["outbound"]]:
        _, action, inputs, expected = vector
        key = (action, json.dumps(inputs, sort_keys=True), bytes.fromhex(expected))
        cases.setdefault(key, vector)
    return list(cases.values())


@pytest.mark.parametrize("vector", outbound_cases(), ids=lambda vector: vector[0])
def test_outbound_vector(vector):
    _, action, row, expected = vector
    match row["form"]:
        case "single" | "side" | "fixed-prefix":
            selector, code = STARTUP[action] if action in STARTUP else ("", ACTIONS[action])
            actual = codec.function(
                code, row.get("side", 0), action=selector, single=row["form"] == "single"
            )
        case "alarm-low":
            actual = codec.countdown(row["minutes"], 0)[0]
        case "alarm-high":
            actual = codec.countdown(row["minutes"], row["action_code"])[1]
        case "white-light":
            actual = codec.rgb(255, 255, 255)
        case "light-timeout":
            assert row["seconds"] in p.LIGHT_TIMERS.values()
            actual = protocol.light_timer(row["seconds"])
        case "repeat-list":
            actual = protocol.QUERY["alarms"]
        case "repeat-delete":
            actual = protocol.delete_alarm(row["id"])
        case "repeat-upsert":
            record = RepeatAlarm.edited(
                row["id"], row["hour"], row["minute"], row["action_code"], tuple(row["weekdays"])
            )
            assert record.raw_7 == row["raw_7"]
            actual = record.with_enabled(row["enabled"]).encode()
        case "clock-sync":
            actual = codec.calendar(NOW, build=codec.record_20_len)
        case _:
            pytest.fail(f"Unrecognized outbound fixture {row}")
    assert actual == bytes.fromhex(expected)


def test_frozen_gatt_and_exact_replies():
    assert [
        (route.service_uuid, route.write_uuid, route.notify_uuid)
        for key in p.TRANSPORTS
        if (route := codec.TRANSPORTS[key])
    ] == [tuple(row) for row in VECTORS["gatt"]]
    assert [EXACT[bytes.fromhex(frame).hex()] for frame, _ in VECTORS["replies"]] == [
        "clock_available",
        "light_available",
        "aroma_available",
        "alarm_saved",
        "alarm_cancelled",
        "music_available",
        "detection_available",
        "snore_available",
        "locked",
        "unlocked",
        "stop_music",
    ]


@pytest.mark.parametrize("vector", [*VECTORS["incoming"], *UPDATE["incoming"]], ids=lambda vector: vector[0])
def test_frozen_receive_envelope(vector):
    _, chunks, expected = vector
    buffer = FrameBuffer()
    events = []
    last = 0
    for timestamp, data in chunks:
        if timestamp - last >= round(p.RECEIVE_EXPIRY_S * 1000):
            buffer.pending.clear()
        last = timestamp
        for frame in buffer.frames(bytes.fromhex(data)):
            parsed = RepeatAlarm.decode(frame)
            if parsed is not None:
                direction, record = parsed
                assert record.raw_7 == expected[len(events)].get("raw_7", 0)
                events.append((direction, record.attributes()))
    assert events == [
        (
            2 if row["kind"] == "list" else 3,
            {
                "slot": row["id"],
                "hour": row["hour"],
                "minute": row["minute"],
                "action_code": row["action_code"],
                "enabled": row["enabled"],
                "weekdays": [DAY_NAMES[day] for day in row["weekdays"]],
            },
        )
        for row in expected
    ]


@pytest.mark.parametrize("row", UPDATE["literal_listener"], ids=lambda row: row["id"])
def test_current_listener_does_not_dispatch_internal_only_literals(row):
    buffer = FrameBuffer(split_common=True)
    data = bytes.fromhex(row["data"])
    if row["id"] == "B10":
        with pytest.raises(ValueError, match="Nonprogressing"):
            list(buffer.frames(data))
        assert not buffer.pending
    else:
        assert list(buffer.frames(data)) == [bytes.fromhex(raw) for raw in row["common"]]


def make_client(route):
    return SimpleNamespace(
        is_connected=True,
        services=[
            SimpleNamespace(
                uuid=route.service_uuid,
                characteristics=[
                    SimpleNamespace(
                        uuid=route.notify_uuid,
                        properties=["notify"],
                        handle=11,
                        descriptors=[],
                    ),
                    SimpleNamespace(
                        uuid=route.write_uuid,
                        handle=12,
                        properties=["write", "write-without-response"],
                        descriptors=[],
                    ),
                    SimpleNamespace(
                        uuid=route.notify_uuid,
                        properties=["notify"],
                        handle=13,
                        descriptors=[],
                    ),
                ],
            ),
        ],
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )


@pytest.fixture
def create(monkeypatch):
    monkeypatch.setattr(bed, "TICK_S", 0.001)
    monkeypatch.setattr(p, "PROBE_DELAY_S", 0)
    monkeypatch.setattr(p, "PRESET_SAVE_S", 0.001)
    monkeypatch.setattr(bed.dt_util, "now", lambda: NOW)

    async def build(product, transport):
        coordinator = MagicMock(controller_state={}, cancel_command=asyncio.Event(), position_started_at=None)
        coordinator.handle_controller_state_updates.side_effect = state_writer(
            coordinator.controller_state
        )
        coordinator.client = make_client(codec.TRANSPORTS[transport])
        controller = bed.JeromeAdjustableBaseController(coordinator, product=product)
        coordinator.controller = controller
        await controller.start_notify()
        return coordinator, controller

    return build


def writes(coordinator):
    return written_frames(coordinator.client)


def written_frames(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def notify(coordinator, raw):
    rx, callback = coordinator.client.start_notify.await_args.args
    callback(rx, bytearray.fromhex(raw))


@pytest.mark.parametrize("model", p.PRODUCTS)
@pytest.mark.parametrize("transport", p.TRANSPORTS)
async def test_live_picker_models_and_transport_startup(create, model, transport):
    coordinator, controller = await create(model, transport)
    expected = (
        ["00", "01", "01", "01"]
        if transport == "n1"
        else [
            "6e02010071",
            "6e08010178",
            "6e0a000179",
            "6e15010185",
        ]
    )
    assert writes(coordinator) == [*expected, "6e200d080301380b1a173b055b"]
    assert coordinator.client.start_notify.await_args.args[0].handle == 11
    assert controller.memory_slot_count == (2 if model in ("HDRN", "JERN") else 1)
    assert controller.supports_light_timer == (model in ("HDRN", "JERN"))
    assert bool(controller.controller_select_specs) == (model in ("HERN", "JERN"))
    assert not controller.supports_single_address_pairing
    assert controller.alarm_capability.weekdays == (model in ("HERN", "JERN"))
    coordinator.client.write_gatt_char.reset_mock()
    await controller.preset_flat()
    await controller.program_memory(1)
    assert writes(coordinator) == (
        ["31", "2b"] if transport == "n1" else ["6e010031a0", "6e01002b9a"]
    )


@pytest.mark.parametrize(
    ("model", "transport", "side", "expected"),
    [("HARN", "n1", None, "00"), ("HDRN", "w1", None, "6e0100006f"),
     ("JERN", "w2", "right", "6e01010070")],
)
async def test_flat_long_press_writes_once_at_three_seconds(create, model, transport, side, expected):
    with virtual_clock() as clock:
        coordinator, controller = await create(model, transport)
        if side is not None:
            controller._select_side(side)
        button = next(spec for spec in controller.controller_button_specs
                      if spec.key == "jerome_adjustable_base_flat_long_press")
        assert button.hold is None
        sent = []
        start = clock.time()
        coordinator.client.write_gatt_char.side_effect = (
            lambda _char, data, **_: sent.append((clock.time() - start, data.hex()))
        )
        await button.press_fn(controller)
    assert sent == [(3, expected)]


async def test_cancelled_flat_long_press_sends_no_frame(create):
    with virtual_clock():
        coordinator, controller = await create("HERN", "w1")
        coordinator.client.write_gatt_char.reset_mock()
        button = next(spec for spec in controller.controller_button_specs
                      if spec.key == "jerome_adjustable_base_flat_long_press")
        asyncio.get_running_loop().call_later(2.999, coordinator.cancel_command.set)
        await button.press_fn(controller)
    assert writes(coordinator) == []


async def test_side_change_and_early_release_keep_admitted_end(create, monkeypatch):
    coordinator, controller = await create("HERN", "w1")
    coordinator.client.write_gatt_char.reset_mock()
    controller._select_side("right")

    async def release_before_movement(_seconds, cancel):
        controller._select_side("left")
        cancel.set()
        return False

    monkeypatch.setattr(controller, "_wait", release_before_movement)
    await controller.hold_control("jerome_adjustable_base_head_up", 1000)
    assert writes(coordinator) == ["6e01016ede"]

    coordinator.cancel_command.clear()
    coordinator.client.write_gatt_char.reset_mock()
    monkeypatch.setattr(controller, "_wait", AsyncMock(return_value=True))

    async def flip_side(*_args, **_kwargs):
        controller._select_side("right")
        coordinator.cancel_command.set()

    coordinator.client.write_gatt_char.side_effect = flip_side
    await controller.hold_control("jerome_adjustable_base_head_up", 100)
    assert writes(coordinator) == ["6e01002493", "6e01006edd"]


async def test_hold_resumes_after_a_stale_refresh_without_replaying_it(create, monkeypatch):
    coordinator, controller = await create("JERN", "w1")
    controller._select_side("right")
    written = []
    with virtual_clock() as clock:
        monkeypatch.setattr(bed, "TICK_S", 0.1)
        await controller.start_notify()
        await asyncio.sleep(0.2)
        clock.begin_phase()

        async def write(_char, frame, **_kwargs):
            written.append((round(clock.elapsed * 1000), frame.hex()))
            if frame == b"\x01":
                await asyncio.sleep(0.245)

        coordinator.client.write_gatt_char.side_effect = write
        asyncio.get_running_loop().call_later(0.45, coordinator.cancel_command.set)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(controller.write_command(b"\x01"))
            tasks.create_task(controller.hold_control("jerome_adjustable_base_head_up", 800))

    assert written[0] == (0, "01")
    assert written[-1] == (450, "6e01016ede")
    refreshes = written[1:-1]
    assert refreshes and all(300 <= at <= 400 and frame == "6e01012494" for at, frame in refreshes)
    assert len({at for at, _ in refreshes}) == len(refreshes)


async def test_reconnect_cannot_receive_end_or_old_notifications(create):
    coordinator, controller = await create("HERN", "w1")
    old_client = coordinator.client
    old_client.write_gatt_char.reset_mock()
    controller._select_side("right")

    async def change_session(*_args, **_kwargs):
        old_client.is_connected = False
        controller.on_disconnect()
        coordinator.client = make_client(codec.TRANSPORTS["n1"])

    old_client.write_gatt_char.side_effect = change_session
    await controller.hold_control("jerome_adjustable_base_head_up", 100)
    assert old_client.write_gatt_char.await_count == 1
    await controller.start_notify()
    assert writes(coordinator) == ["00", "01", "01", "01", "6e200d080301380b1a173b055b"]
    receiver, old_notify = old_client.start_notify.await_args.args
    old_notify(receiver, bytearray.fromhex("6e09010078"))
    assert not controller._clock_ready.is_set()
    coordinator.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="Choose Left"):
        await controller.preset_flat()
    assert writes(coordinator) == []
    controller._select_side("left")
    await controller.preset_flat()
    assert writes(coordinator) == ["31"]


@pytest.mark.parametrize("route", ["w1", "n1"])
async def test_shared_receive_reports_are_link_local_diagnostics(create, route):
    coordinator, controller = await create("HARN", route)
    coordinator.client.write_gatt_char.reset_mock()
    sender, callback = coordinator.client.start_notify.await_args.args
    notify(coordinator, "6e200a0103")
    assert controller.protocol_diagnostics == {}
    notify(coordinator, "0201001ebd" "6e200903010200019e")
    notify(coordinator, "6e23018416" "6e90c101c0")
    observed = {
        "reports": {
            "motor_angle": {"position": 1, "angle": 30},
            "white_light": {"power": True, "state": 1},
            "box_lock_subscription": {"event": "box_lock"},
            "check_capability": {"available": True},
        }
    }
    assert controller.protocol_diagnostics == observed
    assert not controller.supports_lights
    assert writes(coordinator) == []
    notify(coordinator, "6e200903010200009e")  # Invalid sum8.
    notify(coordinator, codec.record_20_len(3, 1, 2, (0,)).hex())  # Missing power byte.
    notify(coordinator, codec.record_20_len(6, 3, 2, (*b"band-name",)).hex())
    notify(coordinator, "6e16010186")
    assert controller.protocol_diagnostics == observed
    notify(coordinator, "6e20090903020001a6")
    assert controller.protocol_diagnostics["reports"]["music_status"] == {"ble": True}
    assert not controller.controller_media_player_specs
    assert writes(coordinator) == []
    controller.on_disconnect()
    await controller.start_notify()
    callback(sender, bytearray.fromhex("6e200903010200019e"))
    assert controller.protocol_diagnostics == {}


async def test_legacy_reports_use_jerome_massage_and_check_bit_order(create):
    coordinator, controller = await create("JERN", "n1")
    notify(coordinator, "6e903b2a63")
    notify(coordinator, "6e90ae29d5")
    notify(coordinator, codec.frame(0x6E, 0x90, 0xC2, 0x20).hex())
    notify(coordinator, codec.frame(0x6E, 0x90, 0xC3, 0x21).hex())
    assert controller.protocol_diagnostics == {
        "reports": {
            "motor_status": {"no": 2, "status": 3, "angle": 42},
            "massage_status": {"mode": 7, "massage1": 1, "massage2": 5, "massage3": 0},
            "check_status": {"status": "stop"},
            "check_result": {"type": "motor", "number": 2, "status": "normal"},
        }
    }
    notify(coordinator, "6e90c2f0b0")
    assert controller.protocol_diagnostics["reports"]["check_status"] == {"status": "start"}


@pytest.mark.parametrize(
    ("frame", "active"),
    [("6e90ba00b8", None), ("6e90b100af", "usb"), ("6e90b0802e", "playing"),
     ("6e90b040ee", "shake"), ("6e90b020ce", "ble")],
)
def test_legacy_music_feedback_uses_each_independent_bit(frame, active):
    assert list(decode_reports(bytes.fromhex(frame))) == [
        ("music_status", {key: key == active for key in ("usb", "playing", "shake", "ble")})
    ]


@pytest.mark.parametrize(
    ("frame", "zones"),
    [("6e200b02010201040206ab", ("head", "foot")),
     ("6e200b02010302040106ac", ("foot", "head"))],
)
async def test_split_massage_feedback_precedes_following_clock(create, frame, zones):
    data = bytes.fromhex(frame)
    assert list(decode_reports(data)) == list(zip(
        ("massage", "massage"), ({zones[0]: 4}, {zones[1]: 6}), strict=True
    ))
    coordinator, controller = await create("JERN", "w1")
    notify(coordinator, frame[:12])
    assert controller.protocol_diagnostics == {}
    notify(coordinator, frame[12:] + "6e09010078")
    report = controller.protocol_diagnostics["reports"]["massage"]
    assert list(report.items()) == [(zones[0], 4), (zones[1], 6)]
    assert controller._clock_ready.is_set()


@pytest.mark.parametrize("clock_prefix", range(6))
async def test_legacy_checksum_header_byte_keeps_the_next_notification(create, clock_prefix):
    coordinator, controller = await create("HARN", "w1")
    motor = "6e903b356e"
    clock = "6e09010078"
    notify(coordinator, motor + clock[:clock_prefix * 2])
    if clock_prefix < 5:
        assert not controller._clock_ready.is_set()
        notify(coordinator, clock[clock_prefix * 2:])
    assert controller.protocol_diagnostics["reports"]["motor_status"] == {
        "no": 2, "status": 3, "angle": 53,
    }
    assert controller._clock_ready.is_set()
    await controller.check_alarm(AlarmRequest(enabled=False, reference_time=NOW))


async def test_alarm_reply_stream_and_record_toggle_preserve_opaque_byte(create):
    coordinator, controller = await create("JERN", "n1")
    coordinator.client.write_gatt_char.reset_mock()
    notify(coordinator, "6e09010078")
    await controller.execute_repeat_alarm(await controller.prepare_repeat_alarm("list", None))
    with_raw = codec.record_20_len(5, 1, 2, (1, 0x8A, 6, 45, 0x58, 0xA1))
    notify(coordinator, with_raw[:4].hex())
    notify(coordinator, (with_raw[4:] + with_raw).hex())
    assert len(controller._records) == 1
    different_same_slot = codec.record_20_len(5, 1, 2, (1, 0x8B, 6, 45, 0x58, 0xA1))
    notify(coordinator, different_same_slot.hex())
    assert len(controller._records) == 2
    updated = codec.record_20_len(5, 1, 3, (1, 0x8A, 6, 45, 0x58, 0xA0))
    notify(coordinator, updated.hex())
    assert [record.repeat for record in controller._records] == [0xA0, 0xA1]
    await controller.execute_repeat_alarm(await controller.prepare_repeat_alarm("enable", 1))
    await controller.configure_alarm(AlarmRequest(enabled=False, slot=1, reference_time=NOW))
    await controller.execute_repeat_alarm(await controller.prepare_repeat_alarm("delete", 1))
    assert writes(coordinator) == [
        "6e2008050100009c",
        "6e200d050101018a062d58a159",
        "6e200d050101018a062d58a058",
        "6e2008050201019f",
    ]


async def test_massage_keys_each_send_one_frame(create):
    coordinator, controller = await create("JERN", "w1")
    controller._select_side("right")
    sent = {}
    for spec in controller.controller_button_specs:
        if "_massage_" in spec.key:
            coordinator.client.write_gatt_char.reset_mock()
            await spec.press_fn(controller)
            sent[spec.key.rsplit("_", 1)[1]] = writes(coordinator)
    assert sent == {
        "4c": ["6e01014cbc"],
        "4e": ["6e01014ebe"],
        "48": ["6e010148b8"],
        "5e": ["6e01015ece"],
    }


async def test_wave_light_gate_and_single_alarm_ack(create):
    coordinator, controller = await create("HDRN", "w5")
    coordinator.client.write_gatt_char.reset_mock()
    with raises_key("jerome_light_not_reported", ServiceValidationError):
        await controller.toggle_light()
    notify(coordinator, "6e0e00037f")
    notify(coordinator, "6e09010078")
    await controller.toggle_light()
    await controller.white_light()
    await controller.light_off()
    await controller.set_light_timer("Always On")
    await controller.configure_alarm(
        AlarmRequest(enabled=True, hour=4, minute=59, wake_action="tv", reference_time=NOW)
    )
    notify(coordinator, "6e07010177")
    assert controller._clock_status == "saved"
    await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=NOW))
    notify(coordinator, "6e07010278")
    assert controller._clock_status == "cancelled"
    assert writes(coordinator) == [
        "6e010050bf",
        "6e0cffff786e0dffff79",
        "6e010075e4",
        "6e0bffff77",
        "6e052c009f",
        "6e060158cd",
        "6e05000073",
        "6e06000074",
    ]


@pytest.mark.parametrize("first,last", [("n1", "w3"), ("w2", "n1")])
async def test_discovery_selects_first_writer_first_notify_and_last_encoding(create, first, last):
    coordinator, controller = await create("JERN", first)
    client = coordinator.client
    first_service = client.services[0]
    first_notify, first_writer, _ = first_service.characteristics
    first_notify.uuid = "custom-notify"
    second_service = make_client(codec.TRANSPORTS[last]).services[0]
    second_writer = second_service.characteristics[1]
    if first == "w2":
        first_writer.properties = ["write-without-response"]
        second_writer.properties = ["write"]
        second_service.characteristics = [second_writer]
    client.services.append(second_service)
    client.write_gatt_char.reset_mock()
    await controller.start_notify()
    client.stop_notify.assert_awaited_once_with(first_notify)
    assert client.start_notify.await_args.args[0] is first_notify
    assert writes(coordinator)[0] == ("00" if last == "n1" else "6e02010071")
    assert client.write_gatt_char.await_args.args[0] is (second_writer if first == "w2" else first_writer)
    assert client.write_gatt_char.await_args.kwargs == {"response": first == "w2"}


async def test_writerless_discovery_rejects_without_leaking_writes_to_next_link(create):
    coordinator, controller = await create("HARN", "w1")
    original = coordinator.client
    original.services[0].characteristics[1].properties = ["write-without-response"]
    original.write_gatt_char.reset_mock()
    with raises_key("jerome_gatt_route", ServiceValidationError):
        await controller.start_notify()
    original.write_gatt_char.assert_not_awaited()
    coordinator.client = make_client(codec.TRANSPORTS["n1"])
    await controller.start_notify()
    assert writes(coordinator) == ["00", "01", "01", "01", "6e200d080301380b1a173b055b"]


async def test_writer_only_link_skips_subscription_and_keeps_manual_controls(create):
    coordinator, controller = await create("HARN", "w1")
    client = make_client(codec.TRANSPORTS["n1"])
    writer = client.services[0].characteristics[1]
    wrong_uuid = SimpleNamespace(uuid="unrelated", properties=["write"])
    indicate_only = SimpleNamespace(uuid="indicate-only", properties=["indicate"])
    client.services[0].characteristics = [wrong_uuid, indicate_only, writer]
    coordinator.client = client

    await controller.start_notify()
    await controller.preset_flat()

    client.start_notify.assert_not_awaited()
    assert writes(coordinator) == ["00", "01", "01", "01", "6e200d080301380b1a173b055b", "31"]
    assert all(call.args[0] is writer for call in client.write_gatt_char.await_args_list)


@pytest.mark.parametrize(("exit_delay", "first_probe_ms"), [(0.2, 1000), (1.25, 1300)])
async def test_probe_window_starts_at_discovery_completion(create, monkeypatch, exit_delay, first_probe_ms):
    coordinator, controller = await create("HARN", "w1")
    with virtual_clock() as clock:
        monkeypatch.setattr(bed, "TICK_S", 0.1)
        monkeypatch.setattr(p, "PROBE_DELAY_S", 1)
        sent = []

        async def write(_char, frame, **_kwargs):
            sent.append((round(clock.time() * 1000), frame.hex()))
            if frame == bytes.fromhex("6e02010071"):
                await asyncio.sleep(exit_delay)

        coordinator.client.write_gatt_char.side_effect = write
        await controller.start_notify()

    assert sent == [
        (0, "6e02010071"),
        (first_probe_ms, "6e08010178"),
        (first_probe_ms + 100, "6e0a000179"),
        (first_probe_ms + 200, "6e15010185"),
        (first_probe_ms + 300, "6e200d080301380b1a173b055b"),
    ]


@pytest.mark.parametrize("case", UPDATE["queue"], ids=lambda case: case["id"])
async def test_write_pump_dispatches_idle_and_backlogged_frames_and_drops_stale_link(create, monkeypatch, case):
    coordinator, controller = await create("HARN", "n1")
    client = coordinator.client
    events = case["events"]
    finishes = iter([(ms, event) for ms, event, *_ in events if event in ("finish", "failure")])
    sent = []

    with virtual_clock() as clock:
        monkeypatch.setattr(bed, "TICK_S", 0.1)
        await controller.start_notify()
        await asyncio.sleep(0.2)
        clock.begin_phase()

        async def write(_char, data, **_kwargs):
            sent.append([round(clock.elapsed * 1000), data.hex(" ").upper()])
            ms, event = next(finishes)
            await asyncio.sleep(max(0, ms / 1000 - clock.elapsed))
            if event == "failure":
                raise OSError("synthetic write failure")

        async def enqueue(ms, data):
            await asyncio.sleep(ms / 1000)
            await controller.write_command(bytes.fromhex(data))

        async def disconnect(ms):
            await asyncio.sleep(ms / 1000)
            client.is_connected = False
            controller.on_disconnect()

        client.write_gatt_char.side_effect = write
        tasks = [enqueue(ms, args[0]) for ms, event, *args in events if event == "enqueue"]
        tasks.extend(disconnect(ms) for ms, event, *_ in events if event == "disconnect")
        errors = await asyncio.gather(*tasks, return_exceptions=True)

    assert sent == case["expected"]
    expected_error = {"Q02": OSError, "Q03": bed.BedNotConnectedError}.get(case["id"])
    assert [type(error) for error in errors if error is not None] == (
        [] if expected_error is None else [expected_error]
    )


@pytest.fixture
async def ha_beds(hass, mock_coordinator_connected, mock_establish_connection, monkeypatch):
    """Real HA scheduler and public service handlers backed by isolated mock clients."""
    from homeassistant.const import CONF_ADDRESS
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed import const
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.services import async_register_services

    targets = []
    monkeypatch.setattr(p, "PROBE_DELAY_S", 0)
    monkeypatch.setattr(p, "PRESET_SAVE_S", 0)
    monkeypatch.setattr(bed, "TICK_S", 0.005)
    monkeypatch.setattr(bed, "ALARM_REPLY_WAIT_S", 0.05)
    await async_register_services(hass)

    def resolve(_hass, device_id):
        target, side = targets[int(device_id)]
        return target, None if side == "both" else side

    monkeypatch.setattr("custom_components.adjustable_bed.services._resolve_sided_target", resolve)

    async def add(model="JERN", *, connection_mode=None, clock_available=True):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            title="Jerome bed",
            data={
                CONF_ADDRESS: f"AA:BB:CC:DD:EE:{len(targets) + 0x70:02X}",
                const.CONF_BED_TYPE: const.BED_TYPE_JEROME_ADJUSTABLE_BASE,
                const.CONF_PROTOCOL_VARIANT: model,
                const.CONF_DISABLE_ANGLE_SENSING: True,
                **({const.CONF_CONNECTION_MODE: connection_mode} if connection_mode else {}),
            },
        )
        entry.add_to_hass(hass)
        target = AdjustableBedCoordinator(hass, entry)
        client = make_client(codec.TRANSPORTS["w1"])
        client.mtu_size = 23

        async def disconnect():
            client.is_connected = False

        client.disconnect = AsyncMock(side_effect=disconnect)
        client.read_gatt_char = AsyncMock()
        mock_establish_connection.side_effect = AsyncMock(return_value=client)
        assert await target.async_connect()
        if clock_available:
            notify(target, "6e09010078")
        notify(target, "6e0e00037f")
        client.write_gatt_char.reset_mock()
        targets.append((target, "both"))
        return target

    async def call(service, **data):
        await hass.services.async_call(
            const.DOMAIN,
            service,
            {"device_id": [str(index) for index in range(len(targets))], **data},
            blocking=True,
        )

    return targets, add, call


async def _register_head_cover(hass, target):
    from homeassistant.components import cover as ha_cover
    from homeassistant.setup import async_setup_component

    from custom_components.adjustable_bed.cover import _cover_entities_for

    assert await async_setup_component(hass, "cover", {})
    head = next(
        entity for entity in _cover_entities_for(hass, target)
        if entity.entity_description.key == "head"
    )
    await hass.data[ha_cover.DATA_COMPONENT].async_add_entities([head])
    return head.entity_id


async def test_public_memory_services_use_the_model_slots(ha_beds):
    _, add, call = ha_beds
    target = await add()
    await call("goto_preset", preset=2)
    await call("save_preset", preset=2)
    assert writes(target) == ["6e01002f9e", "6e01002c9b"]
    with pytest.raises(ServiceValidationError, match="preset"):
        await call("goto_preset", preset=3)
    assert len(writes(target)) == 2


@pytest.mark.parametrize("packet", ["6e90a06e0c", "6e906e016d", "6e23a06e9f"])
@pytest.mark.parametrize("split", [4, 5])
async def test_public_alarm_with_clock_reply_after_payload_marker(ha_beds, packet, split):
    _, add, call = ha_beds
    target = await add("HDRN", clock_available=False)
    notify(target, packet[:split * 2])
    if split < 5:
        notify(target, packet[split * 2:])
    if packet == "6e90a06e0c":
        assert target.controller.protocol_diagnostics["reports"]["massage_status"] == {
            "mode": 0, "massage1": 6, "massage2": 5, "massage3": 1,
        }
    notify(target, "6e09010078")
    await call("set_alarm", enabled=False)
    assert writes(target) == ["6e05000073", "6e06000074"]


@pytest.mark.parametrize("partial_gap", [0.499, 0.501])
async def test_short_alarm_record_keeps_valid_replies_and_bounded_carry(ha_beds, partial_gap):
    _, add, call = ha_beds
    target = await add("JERN", connection_mode="always")
    short = "6e20070501029d"
    head, tail = "6e200d0501", "020100062d58a1d0"
    with virtual_clock():
        # A malformed record cannot suppress a coalesced valid reply or keep an
        # incomplete record alive past the ordinary receive deadline.
        notify(target, short + head)
        await asyncio.sleep(partial_gap)
        notify(target, tail)
        if partial_gap < 0.5:
            await call("set_alarm", enabled=False, slot=1)
            assert writes(target) == ["6e200d0501010100062d58a0ce"]
        else:
            assert target.controller_state[bed.RECORDS] == []
            notify(target, short + head + tail)
            await call("set_alarm", enabled=False, slot=1)
            assert writes(target) == ["6e200d0501010100062d58a0ce"]


async def test_split_feedback_is_visible_in_ha_diagnostics(hass, ha_beds, enable_custom_integrations):
    from custom_components.adjustable_bed.const import DOMAIN
    from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics

    _, add, _ = ha_beds
    target = await add("JERN", connection_mode="always")
    hass.data.setdefault(DOMAIN, {})[target.entry.entry_id] = target
    notify(target, "6e200b02010201040206ab" "6e903b2a63" "6e90ae29d5")
    result = await async_get_config_entry_diagnostics(hass, target.entry)
    reports = result["controller"]["protocol_state"]["reports"]
    assert reports["massage"] == {"head": 4, "foot": 6}
    assert reports["motor_status"] == {"no": 2, "status": 3, "angle": 42}
    assert reports["massage_status"] == {"mode": 7, "massage1": 1, "massage2": 5, "massage3": 0}


@pytest.mark.parametrize(
    ("service", "data", "expected"),
    [
        pytest.param(
            "set_alarm", {"enabled": True, "time": "04:59", "wake_action": "tv"},
            ["6e052c009f", "6e060158cd", "6e01006edd"], id="countdown",
        ),
        pytest.param(
            "hold_control", {"control": "jerome_adjustable_base_head_up", "duration": 2},
            ["6e01002493", "6e01006edd"], id="held-head",
        ),
    ],
)
async def test_public_cover_stop_interrupts_motion_and_lets_alarm_finish(
    hass, ha_beds, monkeypatch, service, data, expected,
):
    _, add, call = ha_beds
    target = await add("HARN")
    head = await _register_head_cover(hass, target)
    monkeypatch.setattr(bed.dt_util, "now", lambda: NOW)
    submitted, settle = asyncio.Event(), asyncio.Event()

    async def write(_characteristic, frame, **_kwargs):
        if frame.hex() == expected[0]:
            submitted.set()
            await settle.wait()

    target.client.write_gatt_char.side_effect = write
    async with asyncio.TaskGroup() as commands:
        commands.create_task(call(service, **data))
        try:
            await asyncio.wait_for(submitted.wait(), 1)
            epoch = target.stop_epoch
            stop = commands.create_task(hass.services.async_call(
                "cover", "stop_cover", {"entity_id": head}, blocking=True,
            ))
            async with asyncio.timeout(1):
                while target.stop_epoch == epoch:
                    await asyncio.sleep(0)
            assert not stop.done()
        finally:
            settle.set()

    assert writes(target) == expected


@pytest.mark.parametrize(
    ("stop_before_low", "reject_high"),
    [pytest.param(True, False, id="before-low"), pytest.param(False, False, id="between-frames"),
     pytest.param(False, True, id="rejected-high")],
)
async def test_public_stop_all_respects_countdown_first_frame_admission(
    ha_beds, monkeypatch, stop_before_low, reject_high,
):
    _, add, call = ha_beds
    monkeypatch.setattr(bed, "TICK_S", 0.1)
    monkeypatch.setattr(bed.dt_util, "now", lambda: NOW)

    with virtual_clock() as clock:
        target = await add("HARN", connection_mode="always")
        controller = target.controller
        client = target.client
        await asyncio.sleep(0.1)
        clock.begin_phase()
        low, high, stop_frame = "6e052c009f", "6e060158cd", "6e01006edd"
        ready = asyncio.Event()
        frames = []
        outcomes = []
        send = controller._send
        configure = controller.configure_alarm

        async def track_alarm(alarm):
            with delivered(outcomes.append):
                await configure(alarm)

        async def track_attempt(link, frame, cancel, **kwargs):
            if frame.hex() == low:
                ready.set()
            return await send(link, frame, cancel, **kwargs)

        async def record_write(_characteristic, frame, **_kwargs):
            frames.append((round(clock.elapsed * 1000), frame.hex()))
            if frame.hex() == high:
                await asyncio.sleep(0.007)
                if reject_high:
                    raise BleakError("receiver rejected high frame")

        async def set_alarm():
            if reject_high:
                with raises_key("bluetooth_command_failed"):
                    await call("set_alarm", enabled=True, time="04:59", wake_action="tv")
            else:
                await call("set_alarm", enabled=True, time="04:59", wake_action="tv")

        monkeypatch.setattr(controller, "configure_alarm", track_alarm)
        monkeypatch.setattr(controller, "_send", track_attempt)
        client.write_gatt_char.side_effect = record_write

        if stop_before_low:
            await controller.ble_lock.acquire()
        async with asyncio.TaskGroup() as commands:
            commands.create_task(set_alarm())
            try:
                await asyncio.wait_for(ready.wait(), 1)
                if not stop_before_low:
                    await asyncio.sleep(0.025)
                    assert frames == [(0, low)]
                epoch = target.stop_epoch
                commands.create_task(call("stop_all"))
                async with asyncio.timeout(1):
                    while target.stop_epoch == epoch:
                        await asyncio.sleep(0)
            finally:
                if stop_before_low:
                    controller.ble_lock.release()

    if stop_before_low:
        assert frames == [(0, stop_frame)]
        assert outcomes == [Delivery.NONE]
    else:
        assert frames == [(0, low), (100, high), (107, stop_frame)]
        assert outcomes == [Delivery.PARTIAL if reject_high else Delivery.SENT]


async def test_public_countdown_reports_partial_delivery_when_link_is_replaced(
    ha_beds, mock_establish_connection, monkeypatch,
):
    _, add, call = ha_beds
    monkeypatch.setattr(bed, "TICK_S", 0.1)
    with virtual_clock() as clock:
        target = await add("HARN", connection_mode="always")
        old = target.client
        controller = target.controller
        disconnected = mock_establish_connection.await_args.kwargs["disconnected_callback"]
        replacement = make_client(codec.TRANSPORTS["w1"])
        replacement.mtu_size = old.mtu_size
        replacement.read_gatt_char = AsyncMock()
        replacement_started = []
        replacement.start_notify.side_effect = lambda *_: replacement_started.append(round(clock.elapsed * 1000))
        mock_establish_connection.side_effect = AsyncMock(return_value=replacement)
        await asyncio.sleep(0.1)
        clock.begin_phase()

        low_written = asyncio.Event()
        outcomes = []
        configure = controller.configure_alarm

        async def track_alarm(alarm):
            with delivered(outcomes.append):
                await configure(alarm)

        async def write_low(_characteristic, frame, **_kwargs):
            if frame.hex() == "6e05000073":
                low_written.set()

        monkeypatch.setattr(controller, "configure_alarm", track_alarm)
        old.write_gatt_char.side_effect = write_low
        setting = asyncio.create_task(call("set_alarm", enabled=False))
        try:
            await asyncio.wait_for(low_written.wait(), 1)
            await asyncio.sleep(0.025)
            old.is_connected = False
            disconnected(old)
            assert await target.async_connect()
            with raises_key("jerome_session_ended", bed.BedNotConnectedError):
                await setting
        finally:
            await asyncio.gather(setting, return_exceptions=True)

    assert replacement_started == [25]
    assert target.client is replacement
    assert written_frames(old) == ["6e05000073"]
    assert writes(target)[:4] == ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]
    assert len(writes(target)) == 5  # The replacement's probes and calendar only.
    assert outcomes == [Delivery.PARTIAL]


@pytest.mark.parametrize("model", p.RESTORED_PRODUCTS)
async def test_restored_model_accepts_confirmed_memory_3_and_refuses_clock_services(ha_beds, model):
    _, add, call = ha_beds
    target = await add(model)
    await call("goto_preset", preset=3)
    with pytest.raises(ServiceValidationError):
        await call("save_preset", preset=3)
    await call("save_preset", preset=3, confirmed=True)
    with pytest.raises(ServiceValidationError):
        await call("jerome_repeat_alarm", operation="list")
    with pytest.raises(ServiceValidationError):
        await call("sync_clock")
    assert writes(target) == ["6e0100309f", "6e01002d9c"]


@pytest.mark.parametrize(("mode", "delay"), [("release", 1), ("idle", 40)])
@pytest.mark.parametrize("reconnect", [False, True])
async def test_explicit_stop_arms_the_timer_for_the_session_that_interrupts_the_preset(
    ha_beds, mock_establish_connection, mode, delay, reconnect,
):
    _, add, call = ha_beds
    target = await add("HARN", connection_mode=mode)
    await call("goto_preset", preset=1)
    old_timer = target._disconnect_timer
    old = target.client
    old_generation = target.connection_generation
    if reconnect:
        assert await target.async_disconnect("test")
        replacement = make_client(codec.TRANSPORTS["w1"])
        replacement.mtu_size = old.mtu_size
        replacement.read_gatt_char = AsyncMock()
        mock_establish_connection.side_effect = AsyncMock(return_value=replacement)

    await call("stop_all")

    assert (target.connection_generation != old_generation) is reconnect
    if reconnect:
        assert written_frames(old) == ["6e01002e9d"]
    assert writes(target)[-3:] == ["6e01002493", "6e01002493", "6e01006edd"]
    assert old_timer.cancelled()
    timer = target._disconnect_timer
    assert timer is not None and not timer.cancelled()
    assert timer.when() - asyncio.get_running_loop().time() == pytest.approx(delay, abs=0.1)


@pytest.mark.parametrize("source", ["service", "cover"])
async def test_public_stop_reconnects_if_the_in_flight_preset_loses_its_link(
    hass, ha_beds, mock_establish_connection, source,
):
    _, add, call = ha_beds
    target = await add("HARN")
    head = await _register_head_cover(hass, target) if source == "cover" else None
    old = target.client
    disconnected = mock_establish_connection.await_args.kwargs["disconnected_callback"]
    submitted, settle = asyncio.Event(), asyncio.Event()

    async def write(*_args, **_kwargs):
        submitted.set()
        await settle.wait()

    old.write_gatt_char.side_effect = write
    replacement = make_client(codec.TRANSPORTS["w1"])
    replacement.mtu_size = old.mtu_size
    replacement.read_gatt_char = AsyncMock()
    mock_establish_connection.side_effect = AsyncMock(return_value=replacement)
    preset = asyncio.create_task(call("goto_preset", preset=1))
    await asyncio.wait_for(submitted.wait(), 1)
    epoch = target.stop_epoch
    stop = asyncio.create_task(
        call("stop_all") if head is None else hass.services.async_call(
            "cover", "stop_cover", {"entity_id": head}, blocking=True,
        )
    )
    try:
        async with asyncio.timeout(1):
            while target.stop_epoch == epoch:
                await asyncio.sleep(0)
        old.is_connected = False
        disconnected(old)
    finally:
        settle.set()
        await asyncio.gather(preset, return_exceptions=True)
        await stop

    assert written_frames(old) == ["6e01002e9d"]
    assert written_frames(replacement)[-3:] == ["6e01002493", "6e01002493", "6e01006edd"]


async def test_connection_timeout_settles_each_attempt_before_retry(ha_beds, mock_establish_connection):
    _, add, _ = ha_beds
    target = await add("HARN")
    assert await target.async_disconnect("test")
    timeouts = []

    with virtual_clock() as clock:
        async def hanging_connect(*_args, **_kwargs):
            started = clock.time()
            assert len(timeouts) == mock_establish_connection.await_count - 1
            try:
                await asyncio.sleep(30)
            finally:
                timeouts.append(round(clock.time() - started, 3))

        mock_establish_connection.reset_mock(side_effect=True)
        mock_establish_connection.side_effect = hanging_connect
        assert not await target.async_connect()

    assert len(timeouts) >= 2
    assert set(timeouts) == {5.0}


@pytest.mark.parametrize("failure", ["discovery", "empty_discovery", "subscription", "timeout"])
async def test_ha_drops_failed_startup_before_reconnecting(ha_beds, mock_establish_connection, failure):
    _, add, call = ha_beds
    target = await add("HARN", connection_mode="always")
    assert await target.async_disconnect("test")
    failed = make_client(codec.TRANSPORTS["w1"])
    fallback = make_client(codec.TRANSPORTS["w1"])
    if failure == "empty_discovery":
        failed.services.clear()
    for client in (failed, fallback):
        client.disconnect = AsyncMock(side_effect=lambda client=client: setattr(client, "is_connected", False))
        client.read_gatt_char = AsyncMock()
        client.mtu_size = 23

    elapsed = []
    with virtual_clock() as clock:
        async def subscribe(*_args):
            if failure == "subscription":
                raise BleakError("descriptor rejected")
            started = clock.time()
            try:
                await asyncio.sleep(30)
            finally:
                elapsed.append(clock.time() - started)

        failed.start_notify.side_effect = subscribe
        attempts = iter((BleakError("discovery failed") if failure == "discovery" else failed, fallback))

        async def connect(*_args, **_kwargs):
            client = next(attempts)
            if isinstance(client, Exception):
                raise client
            if client is fallback and failure != "discovery":
                failed.disconnect.assert_awaited_once()
                if failure != "empty_discovery":
                    failed.stop_notify.assert_awaited_once()
            return client

        mock_establish_connection.side_effect = connect
        assert await target.async_connect()
        if failed.start_notify.await_count:
            sender, callback = failed.start_notify.await_args.args
            callback(sender, bytearray.fromhex("6e09010078"))

    assert elapsed == ([15.0] if failure == "timeout" else [])
    assert target.client is fallback
    failed.write_gatt_char.assert_not_awaited()
    assert target.controller_state[bed.CLOCK] is None
    await call("goto_preset", preset=1)
    assert written_frames(fallback)[-1] == "6e01002e9d"


async def _select_ha_side(target, side):
    from custom_components.adjustable_bed.select import AdjustableBedControllerSelect

    selector = AdjustableBedControllerSelect(target, target.controller.controller_select_specs[0])
    await selector.async_select_option(side)


async def _ha_pair(hass, targets, left, right, *, mode="concurrent", side="both"):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed import const
    from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator

    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "jerome-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(hass, entry, {"left": left, "right": right}, connection_mode=mode)
    targets[:] = [(pair, side)]
    return pair


@pytest.mark.parametrize("mode", ["concurrent", "sequential"])
async def test_paired_stop_reconnects_only_the_side_with_a_live_preset(
    hass, ha_beds, mock_establish_connection, mode,
):
    targets, add, call = ha_beds
    left, right = await add("HARN"), await add("JERN")
    # Only the left receiver has anything to interrupt.
    targets.remove((right, "both"))
    await call("goto_preset", preset=1)
    old_left, old_right = left.client, right.client
    assert await left.async_disconnect("test")
    assert await right.async_disconnect("test")
    await _ha_pair(hass, targets, left, right, mode=mode)

    replacement = make_client(codec.TRANSPORTS["w1"])
    replacement.mtu_size = old_left.mtu_size
    replacement.read_gatt_char = AsyncMock()
    replacement.disconnect = AsyncMock(side_effect=lambda: setattr(replacement, "is_connected", False))
    mock_establish_connection.reset_mock(side_effect=True)
    mock_establish_connection.side_effect = AsyncMock(return_value=replacement)
    await call("stop_all")

    mock_establish_connection.assert_awaited_once()
    assert written_frames(old_left) == ["6e01002e9d"]
    assert not written_frames(old_right)
    assert written_frames(replacement)[-3:] == ["6e01002493", "6e01002493", "6e01006edd"]


@pytest.mark.parametrize("dropped", [False, True])
async def test_paired_failure_cleanup_only_releases_on_the_original_link(
    hass, ha_beds, mock_establish_connection, dropped,
):
    targets, add, call = ha_beds
    left = await add("HARN")
    await call("goto_preset", preset=1)
    old = left.client
    right = await add("HARN")
    pair = await _ha_pair(hass, targets, left, right)
    replacement = make_client(codec.TRANSPORTS["w1"])
    replacement.mtu_size = old.mtu_size
    replacement.read_gatt_char = AsyncMock()
    mock_establish_connection.reset_mock(side_effect=True)
    mock_establish_connection.side_effect = AsyncMock(return_value=replacement)
    if dropped:
        assert await left.async_disconnect("test")

    errors = await pair._stop_children([("left", left)])

    mock_establish_connection.assert_not_awaited()
    replacement.write_gatt_char.assert_not_awaited()
    if dropped:
        assert isinstance(errors.get("left"), bed.BedNotConnectedError)
        assert written_frames(old) == ["6e01002e9d"]
    else:
        assert errors == {}
        assert written_frames(old) == ["6e01002e9d", "6e01006edd"]


async def test_paired_cleanup_rejects_a_restarted_session_on_the_same_client(hass, ha_beds):
    targets, add, call = ha_beds
    left = await add("HARN")
    await call("goto_preset", preset=1)
    right = await add("HARN")
    pair = await _ha_pair(hass, targets, left, right)
    epoch = left.stop_epoch
    generation = left.connection_generation
    client = left.client

    async with left._command_lock:
        stopping = asyncio.create_task(pair._stop_children([("left", left)]))
        async with asyncio.timeout(1):
            while left.stop_epoch == epoch:
                await asyncio.sleep(0)
        await left.controller.start_notify()
        client.write_gatt_char.reset_mock()

    errors = await stopping
    assert left.client is client and left.connection_generation == generation
    assert isinstance(errors.get("left"), bed.BedNotConnectedError)
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("cold", "after"),
    [(False, "same"), (True, "same"), (False, "renotify"), (True, "reconnect")],
)
async def test_linked_preset_failure_only_stops_the_sessions_it_started_on(
    hass, ha_beds, mock_establish_connection, cold, after,
):
    targets, add, call = ha_beds
    left, right = await add("HARN"), await add("HARN")
    await _ha_pair(hass, targets, left, right)
    old, sibling = left.client, right.client
    replacement = None
    if cold:
        assert await left.async_disconnect("test")
        old = make_client(codec.TRANSPORTS["w1"])
        old.mtu_size = 23
        old.disconnect = AsyncMock(side_effect=lambda: setattr(old, "is_connected", False))
        mock_establish_connection.side_effect = AsyncMock(return_value=old)

    submitted, fail = asyncio.Event(), asyncio.Event()
    preset, stop = "6e01002e9d", "6e01006edd"

    async def fail_preset(_characteristic, data, **_kwargs):
        if data.hex() == preset:
            submitted.set()
            await fail.wait()
            raise BleakError("sibling preset write failed")

    sibling.write_gatt_char.side_effect = fail_preset
    action = asyncio.create_task(call("goto_preset", preset=1))
    try:
        async with asyncio.timeout(3):
            await submitted.wait()
            while left.command_scheduler.active is not None or preset not in written_frames(old):
                await asyncio.sleep(0)
        if after == "reconnect":
            assert await left.async_disconnect("test")
            replacement = make_client(codec.TRANSPORTS["w1"])
            replacement.mtu_size = 23
            mock_establish_connection.side_effect = AsyncMock(return_value=replacement)
            assert await left.async_connect()
            replacement.write_gatt_char.reset_mock()
        elif after == "renotify":
            await left.controller.start_notify()
    finally:
        fail.set()
        outcome, = await asyncio.gather(action, return_exceptions=True)

    assert isinstance(outcome, HomeAssistantError)
    assert [frame for frame in written_frames(old) if frame in (preset, stop)] == (
        [preset, stop] if after == "same" else [preset]
    )
    if replacement is not None:
        assert not written_frames(replacement)
    assert written_frames(sibling) == [preset, stop]


@pytest.mark.parametrize("paired", [False, True])
async def test_queued_public_hold_keeps_the_side_selected_at_admission(hass, ha_beds, paired):
    from custom_components.adjustable_bed.beds.cancellation import settled
    from custom_components.adjustable_bed.command_scheduler import current_command_context

    targets, add, call = ha_beds
    target = await add()
    right = await add() if paired else None
    pair = None
    if right is not None:
        await _select_ha_side(right, "right")
        pair = await _ha_pair(hass, targets, target, right)
    started = asyncio.Event()
    release = asyncio.Event()
    contexts = []

    async def occupy(_controller):
        contexts.append(current_command_context())
        started.set()
        await settled(release.wait())

    occupying = asyncio.create_task(target.async_execute_controller_command(occupy))
    await started.wait()
    running = asyncio.create_task(
        call("hold_control", control="jerome_adjustable_base_head_up", duration=0.3)
    )
    try:
        await asyncio.wait_for(contexts[0].cancel_event.wait(), 1)
        await _select_ha_side(target, "right")
        if right is not None:
            await _select_ha_side(right, "left")
    finally:
        release.set()
        await asyncio.gather(occupying, running)
    assert "6e01002493" in writes(target)
    assert set(writes(target)) == {"6e01002493", "6e01006edd"}
    if right is not None and pair is not None:
        assert set(writes(right)) == {"6e01012494", "6e01016ede"}
        await pair.async_shutdown()


async def test_public_stop_during_shielded_release_sends_only_the_admitted_end(ha_beds):
    _, add, call = ha_beds
    target = await add()
    await _select_ha_side(target, "right")
    release_started = asyncio.Event()
    let_release_finish = asyncio.Event()

    async def write(_characteristic, frame, **_kwargs):
        if frame == bytes.fromhex("6e01016ede"):
            release_started.set()
            await let_release_finish.wait()

    target.client.write_gatt_char.side_effect = write
    moving = asyncio.create_task(
        call("hold_control", control="jerome_adjustable_base_head_up", duration=0.1)
    )
    await asyncio.wait_for(release_started.wait(), 1)
    await _select_ha_side(target, "left")
    stop_epoch = target.stop_epoch
    stopping = asyncio.create_task(call("stop_all"))
    try:
        async with asyncio.timeout(1):
            while target.stop_epoch == stop_epoch:
                await asyncio.sleep(0)
    finally:
        let_release_finish.set()
        await asyncio.gather(moving, stopping)
    assert [frame for frame in writes(target) if frame in ("6e01016ede", "6e01006edd")] == [
        "6e01016ede"
    ]


async def test_public_repeat_edit_refreshes_before_disabling_the_slot(ha_beds):
    _, add, call = ha_beds
    target = await add()
    notify(target, "6e200d050102018a062d58a15a")
    assert target.controller._records[0].raw_7 == 0x8A
    await call("set_alarm", enabled=True, time="07:15", slot=1, wake_action="zero_g")
    assert target.controller._records == []
    assert writes(target) == ["6e200d0501010100070f4501ff", "6e2008050100009c"]

    async def reply(_char, frame, **_kwargs):
        if frame == protocol.QUERY["alarms"]:
            notify(target, codec.record_20_len(5, 1, 2, (1, 0x8B, 7, 15, 0x45, 1)).hex())

    target.client.write_gatt_char.side_effect = reply
    await call("set_alarm", enabled=False, slot=1)
    assert writes(target)[2:] == ["6e2008050100009c", "6e200d050101018b070f450089"]


@pytest.mark.parametrize("confirm_edit", [True, False])
async def test_public_repeat_disable_uses_only_a_confirmed_schedule(
    ha_beds, monkeypatch, confirm_edit
):
    _, add, call = ha_beds
    target = await add()
    await call("jerome_repeat_alarm", operation="list")
    await call("set_alarm", enabled=True, time="07:15", slot=1, wake_action="zero_g")

    # The earlier list's response arrives after the edit and its refresh request.
    notify(target, "6e200d050102018a062d58a15a")
    if confirm_edit:
        notify(target, codec.record_20_len(5, 1, 2, (1, 0x8B, 7, 15, 0x45, 1)).hex())

    before_disable = len(writes(target))
    if confirm_edit:
        await call("set_alarm", enabled=False, slot=1)
        assert writes(target)[before_disable:] == ["6e200d050101018b070f450089"]
    else:
        monkeypatch.setattr(bed, "ALARM_REPLY_WAIT_S", 0.05)
        with raises_key("jerome_alarm_slot_not_reported"):
            await call("set_alarm", enabled=False, slot=1)
        assert writes(target)[before_disable:] == [protocol.QUERY["alarms"].hex()]


async def test_public_repeat_disable_ignores_update_from_before_confirmed_edit(ha_beds):
    _, add, call = ha_beds
    target = await add()
    await call("jerome_repeat_alarm", operation="list")
    notify(target, "6e200d050102018a062d58a15a")
    await call("set_alarm", enabled=False, slot=1)
    await call("set_alarm", enabled=True, time="07:15", slot=1, wake_action="zero_g")
    notify(target, codec.record_20_len(5, 1, 2, (1, 0x8B, 7, 15, 0x45, 1)).hex())
    notify(target, codec.record_20_len(5, 1, 3, (1, 0x8A, 6, 45, 0x58, 0xA0)).hex())

    before_disable = len(writes(target))
    await call("set_alarm", enabled=False, slot=1)
    assert writes(target)[before_disable:] == ["6e200d050101018b070f450089"]


@pytest.mark.parametrize("local_edit", ["replace", "delete"])
async def test_public_explicit_list_accepts_external_edit_on_a_fresh_link(
    ha_beds, mock_establish_connection, local_edit
):
    _, add, call = ha_beds
    target = await add()
    old_client = target.client
    receiver, retired = old_client.start_notify.await_args.args
    old_generation = target.connection_generation
    edited = codec.record_20_len(5, 1, 2, (1, 0x8B, 7, 15, 0x45, 1))
    external = codec.record_20_len(5, 1, 2, (1, 0x99, 8, 30, 0x58, 0xA1))
    if local_edit == "replace":
        await call("set_alarm", enabled=True, time="07:15", slot=1, wake_action="zero_g")
        notify(target, edited.hex())
    else:
        notify(target, edited.hex())
        await call("jerome_repeat_alarm", operation="delete", slot=1)
    notify(target, external.hex())
    assert [record.raw_7 for record in target.controller._records] == (
        [0x8B] if local_edit == "replace" else []
    )

    client = make_client(codec.TRANSPORTS["w1"])
    client.mtu_size = 23
    client.disconnect = AsyncMock()
    client.read_gatt_char = AsyncMock()
    mock_establish_connection.side_effect = AsyncMock(return_value=client)

    async def reply(_char, frame, **_kwargs):
        if frame == bytes.fromhex("6e08010178"):
            notify(target, "6e09010078")
        elif frame == protocol.QUERY["alarms"]:
            notify(target, external.hex())

    client.write_gatt_char.side_effect = reply
    await call("jerome_repeat_alarm", operation="list")
    assert target.client is client and target.connection_generation != old_generation
    assert not old_client.is_connected
    assert target.controller._records == [RepeatAlarm(1, 0x99, 8, 30, 0x58, 0xA1)]

    retired(receiver, bytearray(edited))
    retired(receiver, bytearray(codec.record_20_len(5, 1, 3, (1, 0x8B, 7, 15, 0x45, 1))))
    await call("set_alarm", enabled=False, slot=1)
    assert writes(target)[-2:] == [
        protocol.QUERY["alarms"].hex(),
        RepeatAlarm(1, 0x99, 8, 30, 0x58, 0xA0).encode().hex(),
    ]


async def test_public_explicit_list_keeps_the_guard_when_the_ble_link_cannot_close(ha_beds):
    _, add, call = ha_beds
    target = await add()
    await call("set_alarm", enabled=True, time="07:15", slot=1, wake_action="zero_g")
    target.client.disconnect.side_effect = None
    with raises_key("jerome_alarm_refresh_needs_link"):
        await call("jerome_repeat_alarm", operation="list")

    assert target.client.is_connected
    notify(target, "6e09010078")
    notify(target, "6e200d050102018a062d58a15a")
    before_disable = len(writes(target))
    with raises_key("jerome_alarm_slot_not_reported"):
        await call("set_alarm", enabled=False, slot=1)
    assert writes(target)[before_disable:] == [protocol.QUERY["alarms"].hex()]


async def test_public_repeat_disable_reads_recovered_notification_session(ha_beds):
    _, add, call = ha_beds
    target = await add()
    controller = target.controller
    client = target.client
    await call("set_alarm", enabled=True, time="07:15", slot=1, wake_action="zero_g")
    receiver, retired = client.start_notify.await_args.args
    disconnect = client.disconnect.side_effect
    client.disconnect.side_effect = None
    try:
        assert not await target.async_disconnect()
    finally:
        client.disconnect.side_effect = disconnect
    assert target.client is client and target.controller is controller
    assert client.start_notify.await_args.args[1] is not retired
    notify(target, "6e09010078")

    edited = codec.record_20_len(5, 1, 2, (1, 0x8B, 7, 15, 0x45, 1))
    retired(receiver, bytearray(edited))
    assert controller._records == []

    async def reply(_char, frame, **_kwargs):
        if frame == protocol.QUERY["alarms"]:
            recorded = codec.record_20_len(5, 1, 2, (1, 0x99, 8, 30, 0x58, 0xA1))
            notify(target, recorded.hex())

    client.write_gatt_char.side_effect = reply
    before_disable = len(writes(target))
    await call("set_alarm", enabled=False, slot=1)
    assert writes(target)[before_disable:] == [
        protocol.QUERY["alarms"].hex(),
        RepeatAlarm(1, 0x99, 8, 30, 0x58, 0xA0).encode().hex(),
    ]


async def test_public_repeat_enable_ignores_delayed_update_for_a_deleted_slot(ha_beds):
    _, add, call = ha_beds
    target = await add()
    await call("set_alarm", enabled=True, time="07:15", slot=1, wake_action="zero_g")
    notify(target, codec.record_20_len(5, 1, 2, (1, 0x8B, 7, 15, 0x45, 1)).hex())
    await call("set_alarm", enabled=False, slot=1)
    await call("jerome_repeat_alarm", operation="delete", slot=1)
    notify(target, codec.record_20_len(5, 1, 3, (1, 0x8C, 7, 15, 0x45, 0)).hex())
    notify(target, codec.record_20_len(5, 1, 2, (1, 0x8B, 7, 15, 0x45, 1)).hex())

    before_enable = len(writes(target))
    with raises_key("jerome_alarm_slot_not_reported"):
        await call("jerome_repeat_alarm", operation="enable", slot=1)
    assert writes(target)[before_enable:] == [protocol.QUERY["alarms"].hex()]


@pytest.mark.parametrize("setting", ["massage", "light"])
async def test_public_timer_write_does_not_publish_after_its_session_end(ha_beds, setting):
    from custom_components.adjustable_bed.select import (
        LIGHT_TIMER_DESCRIPTION,
        MASSAGE_TIMER_DESCRIPTION,
        AdjustableBedControllerStateSelect,
        AdjustableBedMassageTimerSelect,
    )
    from custom_components.adjustable_bed.state_keys import (
        LIGHT_TIMER_OPTION,
        MASSAGE_TIMER_MINUTES,
    )

    _, add, _ = ha_beds
    target = await add()
    if setting == "massage":
        selector = AdjustableBedMassageTimerSelect(
            target, MASSAGE_TIMER_DESCRIPTION, [10, 20, 30], has_off=False
        )
        option, key = "10 min", MASSAGE_TIMER_MINUTES
    else:
        selector = AdjustableBedControllerStateSelect(
            target, LIGHT_TIMER_DESCRIPTION, ["Always On", "5 min"]
        )
        option, key = "5 min", LIGHT_TIMER_OPTION
    writing = asyncio.Event()
    finish = asyncio.Event()

    async def block(*_args, **_kwargs):
        writing.set()
        await finish.wait()

    target.client.write_gatt_char.side_effect = block
    pending = asyncio.create_task(selector.async_select_option(option))
    await asyncio.wait_for(writing.wait(), 1)
    try:
        target.controller.on_disconnect()
        assert target.controller_state[key] is None
    finally:
        finish.set()
        await pending
    assert target.controller_state[key] is None


@pytest.mark.parametrize("paired", [False, True])
@pytest.mark.parametrize("operation", ["enable", "delete"])
async def test_repeat_mutation_first_checks_all_receivers(hass, ha_beds, paired, operation):
    targets, add, call = ha_beds
    left, right = await add(), await add()
    pair = await _ha_pair(hass, targets, left, right) if paired else None
    notify(left, "6e200d0501020100062d58a1d0")
    with pytest.raises(ServiceValidationError, match="did not report that alarm slot"):
        await call("jerome_repeat_alarm", operation=operation, slot=1)
    assert writes(left) == []
    assert writes(right) == ["6e2008050100009c"]

    notify(right, "6e200d0501020100062d58a1d0")
    await call("jerome_repeat_alarm", operation=operation, slot=1)
    expected = "6e2008050201019f" if operation == "delete" else "6e200d0501010100062d58a1cf"
    assert writes(left) == [expected]
    assert writes(right) == ["6e2008050100009c", expected]
    if pair is not None:
        await pair.async_shutdown()


@pytest.mark.parametrize(
    ("operation", "expected"),
    [("enable", "6e200d0501010100062d58a1cf"), ("delete", "6e2008050201019f")],
)
async def test_public_repeat_mutation_keeps_selected_sequential_link(
    hass, ha_beds, operation, expected
):
    targets, add, call = ha_beds
    left, right = await add(), await add()
    left_client, right_client = left.client, right.client
    pair = await _ha_pair(hass, targets, left, right, mode="sequential")

    async def write(_char, frame, **_kwargs):
        assert left_client.is_connected and not right_client.is_connected
        if frame == protocol.QUERY["alarms"]:
            notify(left, "6e200d0501020100062d58a1d0")

    left_client.write_gatt_char.side_effect = write
    try:
        with raises_key("jerome_alarm_needs_two_links", ServiceValidationError):
            await call("jerome_repeat_alarm", operation=operation, slot=1)
        assert not written_frames(left_client) and not written_frames(right_client)

        await call("jerome_repeat_alarm", operation=operation, slot=1, side="left")
        assert written_frames(left_client) == [protocol.QUERY["alarms"].hex(), expected]
        assert not written_frames(right_client)
        assert not left_client.is_connected
    finally:
        await pair.async_shutdown()


async def test_public_repeat_mutation_validates_mixed_receivers_before_writing(hass, ha_beds):
    targets, add, call = ha_beds
    left, right, standalone = await add(), await add(), await add()
    left_client = left.client
    pair = await _ha_pair(hass, targets, left, right, mode="sequential", side="left")
    targets.append((standalone, "both"))
    record = "6e200d0501020100062d58a1d0"
    notify(left, record)

    try:
        with raises_key("jerome_alarm_slot_not_reported", ServiceValidationError):
            await call("jerome_repeat_alarm", operation="enable", slot=1)
        assert not written_frames(left_client)
        assert not written_frames(right.client)
        assert writes(standalone) == [protocol.QUERY["alarms"].hex()]

        notify(standalone, record)
        await call("jerome_repeat_alarm", operation="enable", slot=1)
        assert written_frames(left_client) == ["6e200d0501010100062d58a1cf"]
        assert writes(standalone) == [protocol.QUERY["alarms"].hex(), "6e200d0501010100062d58a1cf"]
    finally:
        await pair.async_shutdown()


async def test_public_repeat_mutation_reports_stop_after_partial_write(ha_beds):
    _, add, call = ha_beds
    first, second = await add(), await add()
    for target in (first, second):
        notify(target, "6e200d0501020100062d58a1d0")
    change = "6e2008050201019f"

    async def write(_char, frame, **_kwargs):
        if frame.hex() == change:
            await second.async_stop_command()

    first.client.write_gatt_char.side_effect = write
    with raises_key("action_stopped"):
        await call("jerome_repeat_alarm", operation="delete", slot=1)
    assert writes(first) == [change]
    assert change not in writes(second)


async def test_repeat_alarm_service_lists_from_connected_controller(ha_beds):
    _, add, call = ha_beds
    target = await add()
    await call("jerome_repeat_alarm", operation="list")
    assert writes(target) == ["6e2008050100009c"]


async def test_public_delete_cannot_clear_a_replacement_sessions_records(ha_beds):
    _, add, call = ha_beds
    target = await add()
    record = "6e200d0501020100062d58a1d0"
    notify(target, record)
    original = target.controller
    writing = asyncio.Event()
    finish = asyncio.Event()

    async def block_delete(_characteristic, frame, **_kwargs):
        if frame == bytes.fromhex("6e2008050201019f"):
            writing.set()
            await finish.wait()

    target.client.write_gatt_char.side_effect = block_delete
    pending = asyncio.create_task(call("jerome_repeat_alarm", operation="delete", slot=1))
    await asyncio.wait_for(writing.wait(), 1)
    try:
        original.on_disconnect()
        replacement = bed.JeromeAdjustableBaseController(target, product="JERN")
        target._controller = replacement
        await replacement.start_notify()
        notify(target, "6e09010078")
        notify(target, record)
        assert target.controller_state[bed.RECORDS][0]["slot"] == 1
    finally:
        finish.set()
        await pending
    assert target.controller_state[bed.RECORDS][0]["slot"] == 1
