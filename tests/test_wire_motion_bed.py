"""Motion Bed legacy and modular wire behavior at both capture instants."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.motion_bed import ModularMotionBed, MotionBed, build

IQ, S4, SPLIT = "motion_bed", "motion_bed:s4_n", "motion_bed:qms_430"
FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
LAST = "0000ffff-0000-1000-8000-00805f9b34fb"
RECONNECT = "reconnect:fault:link_loss"
# WeitiaoW1Fragment:94/98, WeitiaoW7Fragment:116, SleepAdjustActivity:188/255/281.
BACK = "ffffffff05000000039701"
RIGHT_BACK = "ffffffff050000000d16c5"
STOP = "ffffffff0500000000d700"
ADJUST = "ffffffff05000002039661"
POSITIONS = "ffffffff02000f0b001804"
HOME = "ffffffff01000a0b0f2104"
SLEEP = "ffffffff02000a0a1204"
VOLUME = "ffffffff0100150b001d04"
# HomeActivity:337 local clock at connect, manual sync and reconnect. The
# Kathmandu instant crosses midnight from Wednesday UTC to Thursday local.
START = ("ffffffff01000111030406052601024a04", "ffffffff0100011102195704260716c804")
CLOCKS = {
    IQ: (
        ("ffffffff01000111030430052601027404", "ffffffff01000111030437052601027b04"),
        ("ffffffff01000111022021042607169904", "ffffffff0100011102202804260716a004"),
    ),
    S4: (
        ("ffffffff01000111030435052601027904", "ffffffff01000111030441052601028504"),
        ("ffffffff01000111022026042607169e04", "ffffffff0100011102203204260716aa04"),
    ),
    SPLIT: (
        ("ffffffff01000111030433052601027704", "ffffffff01000111030440052601028404"),
        ("ffffffff01000111022024042607169c04", "ffffffff0100011102203104260716a904"),
    ),
}
STANDARD_QUERIES = (
    "ffffffff03002800091f0e",
    "ffffffff0300310009cec9",
    "ffffffff03001600097ec2",
    "ffffffff03001f0009aec0",
    "ffffffff03003a0009bf0b",
)
SPLIT_QUERIES = (
    "ffffffff0300640009ded9",
    "ffffffff03006d00090edb",
    "ffffffff03007600097edc",
    "ffffffff03007f0009aede",
)
HUB = "motion_bed:tl_q"
MOTOR = "motion_bed:tl_b"
AIR = "motion_bed:tl_a"
THERMAL = "motion_bed:tl_w"
HUB_QUERY = "ffffffff010026140f0000000000000000004604"
ALL_MODULES = "ffffffff01002714000a00000b00000c00000000"
MOTOR_STATUS = "ffffffff01002a14000000000000000000003b04"
THERMAL_FULL = "fffffffffe1000000000000000aa4d8b"
THERMAL_POLL = "fffffffffe1000010000000000aa5d4b"


@pytest.fixture
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="motion_bed")


def _writes(trace: wire_contract.Timeline, command: str) -> list[tuple[int, str]]:
    rows = [op for op in trace.operations if op.command == command]
    return [
        (op.at_ms - rows[0].at_ms, op.payload.hex()) for op in rows if isinstance(op.kind, bool)
    ]


def _reported(
    trace: wire_contract.Timeline,
    command: str,
    query: str,
    reply: str,
    *,
    offset: int | None = None,
) -> dict[str, object]:
    """Only state published at delivery of the notification caused by this exact request."""
    [(index, event)] = [
        (n, event)
        for n, event in enumerate(trace.device, 1)
        if event[2] == "notify"
        and event[4] == reply
        and trace.operations[event[1] - 1].command == command
    ]
    op = trace.operations[event[1] - 1]
    assert op.payload.hex() == query and event[0] == op.at_ms + 7
    if offset is not None:
        start = next(row.at_ms for row in trace.operations if row.command == command)
        assert op.at_ms - start == offset
    return {
        key.removeprefix("motion_bed_"): value
        for at, ordinal, kind, key, value in trace.published
        if (at, ordinal, kind) == (event[0], index, "state")
    }


def test_receiver_checks_endpoints_integrity_and_elapsed_motion() -> None:
    bed, notify = MotionBed("K2M", LAST), Mock()

    def write(frame: str, at_ms: int) -> None:
        bed.respond_gatt("write", LAST, FFE1, bytes.fromhex(frame), at_ms, notify)

    with pytest.raises(ValueError, match="last FFE1"):
        bed.respond_gatt("subscribe", "other", FFE1, b"", 0, notify)
    with pytest.raises(ValueError, match="before subscription"):
        write(BACK, 0)
    bed.respond_gatt("subscribe", LAST, FFE1, b"", 0, notify)
    # clock-0 and the same date with an incorrect weekday but a valid sum.
    write("ffffffff0100011107450003260930bd04", 1)
    with pytest.raises(ValueError, match="weekday"):
        write("ffffffff0100011107450004260930be04", 2)
    assert bed.clock == datetime(2026, 9, 30, 7, 45)
    with pytest.raises(ValueError, match="checksum"):
        write("ffffffff02000f0b001904", 3)
    # positions-unsigned and SleepAdjustActivity:181/204. C moves before A.
    bed.positions[:] = bytes.fromhex("afbfff01")
    write(POSITIONS, 4)
    notify.assert_called_once_with(FFE1, bytes.fromhex("ffffffff02000f0eafbfff01"))
    write("ffffffff0500000204d7a3", 10)
    with pytest.raises(ValueError, match="checksum"):
        write("ffffffff0500000000d701", 300)
    with pytest.raises(ValueError, match="without release"):
        bed.respond("before", "-", b"", 310, notify)
    write(POSITIONS, 510)
    notify.assert_called_with(FFE1, bytes.fromhex("ffffffff02000f0eafbffd01"))
    write(STOP, 1010)
    write("ffffffff050000020117a0", 1020)
    write(STOP, 2020)
    write(POSITIONS, 6020)
    notify.assert_called_with(FFE1, bytes.fromhex("ffffffff02000f0eb3bffb01"))
    assert bed.moving is None


def test_receiver_selection_and_refusals_require_the_matching_route_and_state() -> None:
    route = Route(
        "motion_bed",
        None,
        "arbitrary-label",
        {"services": {LAST: [FFE1]}},
        {"ble_device_name": "QMS-430"},
    )
    first, second = build(route), build(route)
    assert first and second and first.bed is not second.bed
    assert build(replace(route, layout={"services": {LAST: []}})) is None
    assert build(replace(route, entry_data={"ble_device_name": "TL-C"})) is None
    assert build(replace(route, bed_type="woosa")) is None
    refusal = ("head_up", "ValueError", "Use the explicitly named Motion Bed movement control")
    assert first.bed.intended(*refusal, declared=False)
    assert first.bed.intended(*refusal, declared=True) is None
    ordinary = MotionBed("K2M", LAST)
    assert ordinary.intended(*refusal, declared=False) is None
    ordinary.respond("subscribe", FFE1, b"", 0, Mock())
    for query, name, detail in (
        (SLEEP, "switch:motion_bed_sleep_enabled=off", "The bed has not reported this setting yet"),
        (
            HOME,
            "button:motion_bed_music",
            "The bed has not reported a speaker. Reconnect it and try again",
        ),
    ):
        assert ordinary.intended(name, "ValueError", detail, declared=True) is None
        ordinary.respond("write", FFE1, bytes.fromhex(query), 7, Mock())
        assert ordinary.intended(name, "ValueError", detail, declared=True)
        assert ordinary.intended(name, "ValueError", detail + "!", declared=True) is None
        assert ordinary.intended(name, "ConnectionError", detail, declared=True) is None
    assert (
        ordinary.intended(
            "fault:link_loss", "ConnectionError", "Motion Bed target/session changed", declared=True
        )
        is None
    )


def test_modular_receiver_moves_only_the_bound_direction_and_releases() -> None:
    bed, notify = ModularMotionBed("TL-B", LAST), Mock()
    bed.respond("subscribe", FFE1, b"", 0, notify)
    with pytest.raises(ValueError, match="unsupported Motion Bed module write"):
        bed.respond("write", FFE1, bytes.fromhex(BACK), 0, notify)
    bed.respond("write", FFE1, bytes.fromhex("ffffffff0500000004d6c3"), 0, notify)
    bed.respond("write", FFE1, bytes.fromhex(STOP), 650, notify)
    assert bed.positions == bytes([10, 10, 8, 10]) and bed.moving is None
    notify.assert_not_called()


def test_136_sleep_requests_keep_the_released_bytes_and_reported_slots(
    snapshot: wire_store.Snapshot,
) -> None:
    for instant in (0, 1):
        trace = wire_contract.timeline(snapshot["scenarios"][IQ], snapshot["chars"], instant)
        assert _writes(trace, "sleep_timer:bedtime") == [(0, "ffffffff02000d0b081e04")]
        assert _writes(trace, "sleep_timer:fall") == [(0, "ffffffff0200150b042204")]
        bedtime = _reported(
            trace, "sleep_timer:bedtime_status", "ffffffff02000e0b001704", "ffffffff02000e0b0800"
        )
        assert bedtime["sleep_timer"] == 8 and bedtime["fall_timer"] is None
        fall = _reported(
            trace, "sleep_report:timer", "ffffffff0200160b001f04", "ffffffff0200160b04"
        )
        assert fall["fall_timer"] == 4 and fall["sleep_timer"] == 8
        month = _reported(
            trace,
            "sleep_report:month",
            "ffffffff0200030b1e2a04",
            "ffffffff020003141e50643c030501283c",
        )
        assert month["month_days"] == 30 and month["month_average_sleep"] == 8.0


@pytest.mark.parametrize("instant", [0, 1])
def test_modular_startup_and_both_clocks(snapshot: wire_store.Snapshot, instant: int) -> None:
    def timeline(sid: str) -> wire_contract.Timeline:
        return wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)

    motor_clock = ("ffffffff01000111030405052601024904", "ffffffff0100011102195604260716c704")[
        instant
    ]
    heat_clock = (
        "fffffffffe14000700002601020304050500aedf",
        "fffffffffe1400070000260716021956040001e6",
    )[instant]
    assert _writes(timeline(MOTOR), "connect") == [(400, motor_clock), (407, MOTOR_STATUS)]
    assert _writes(timeline(THERMAL), "connect") == [(400, THERMAL_FULL), (407, heat_clock)]
    assert _writes(timeline(AIR), "connect") == [(200, "ffffffffff14020900000000000000000000a640")]
    assert _writes(timeline(AIR), "stop_all") == [(0, "ffffffffff0b0100005cf0")]
    assert not _writes(timeline(AIR), "sync_clock")
    assert snapshot["scenarios"][AIR]["commands"]["sync_clock"]["intended"]
    hub = timeline(HUB)
    assert _writes(hub, "connect") == [(300, HUB_QUERY)]
    present = _reported(hub, "connect", HUB_QUERY, ALL_MODULES)
    assert all(present[f"{module}_module_present"] for module in ("motor", "air", "thermal"))
    assert present["active_module"] == "motor"
    assert _reported(hub, "module:query", HUB_QUERY, ALL_MODULES)["motor_module_present"] is True
    # These are manual clock writes. The registered hub STOP test exercises
    # startup timing and command serialization with the real coordinator.
    assert _writes(hub, "sync_clock:thermal") == [
        (
            0,
            (
                "fffffffffe140007000026010203041205001edb",
                "fffffffffe140007000026071602200304001d6a",
            )[instant],
        )
    ]
    assert _writes(hub, "sync_clock:motor") == [
        (
            0,
            (
                "ffffffff01000111030412052601025604",
                "ffffffff01000111022003042607167b04",
            )[instant],
        )
    ]
    for trace in (hub, timeline(MOTOR)):
        assert _writes(trace, "lease:expire") == [(0, "ffffffff0500000004d6c3"), (650, STOP)]
        assert _writes(trace, "lease:stop") == [
            (0, "ffffffff0500000004d6c3"),
            (325, STOP),
            (332, STOP),
        ]
        alarm = _reported(
            trace,
            "set_alarm:enabled",
            "ffffffff01000213010630008201010101cf04",
            "ffffffff010004130f06300082010101010000",
        )
        assert alarm["alarm_enabled"] is True and alarm["alarm_weekday_mask"] == 0x82
    assert _writes(hub, "module:delete_air") == [(0, "ffffffff010028140b0000000000000001004504")]
    assert (
        _reported(
            hub, "module:query_after_delete", HUB_QUERY, "ffffffff01002714000a00000000000c00000000"
        )["air_module_present"]
        is False
    )
    assert _writes(hub, "module:bind_air") == [(0, "ffffffff010028140b0123456789ab0000004806")]
    assert any(
        event[4] == ALL_MODULES
        and event[0] > max(op.at_ms for op in hub.operations if op.command == "module:bind_air")
        for event in hub.device
    )


@pytest.mark.parametrize("sid", [HUB, THERMAL])
def test_thermal_schedule_reports_the_explicit_time_and_valid_gear(
    snapshot: wire_store.Snapshot, sid: str
) -> None:
    for instant in (0, 1):
        trace = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)
        assert _writes(trace, "thermal:schedule") == [
            (0, "fffffffffe14000200002130000204000000f145")
        ]
        assert _writes(trace, "thermal:timer_on") == [(0, "fffffffffe1000030000010000aa7f77")]
        status = _reported(
            trace, "thermal:status", THERMAL_FULL, "fffffffffe140000011104213002043025190000"
        )
        assert status["thermal_timer_enabled"] is True
        assert (status["thermal_timer_hour"], status["thermal_timer_minute"]) == ("21", "30")
        assert (status["thermal_timer_mode"], status["thermal_timer_gear"]) == (2, "04")
        assert status["thermal_temperature"] == 30.25 and status["thermal_low_water"] is True
        periodic = _reported(
            trace, "thermal:status", THERMAL_POLL, "fffffffffe140001010104000000002503"
        )
        assert periodic["thermal_temperature"] == 25.3


@pytest.mark.parametrize("sid", [IQ, S4, SPLIT])
def test_startup_both_hold_endings_and_new_subscription(
    snapshot: wire_store.Snapshot, sid: str
) -> None:
    case = snapshot["scenarios"][sid]
    info, calls = case["info"], case["commands"]
    assert info["time_controls"] == ["clock", "alarm"] and not wire_contract.missing_time_controls(
        case
    )
    assert not info.get("interrupted_writes")
    for instant, (manual, fresh) in enumerate(CLOCKS[sid]):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        assert [(op.command, op.kind) for op in trace.operations if isinstance(op.kind, str)] == [
            ("connect", "notify"),
            (RECONNECT, "notify"),
        ]
        for op in trace.operations:
            assert op.characteristic == FFE1
            if op.kind != "notify":
                assert op.kind is (sid != SPLIT)
        if sid == SPLIT:
            assert info["gatt_services"] == {
                str(i): LAST for i in range(1, len(trace.operations) + 1)
            }
        for cmd, clock in (("connect", START[instant]), (RECONNECT, fresh)):
            queries = SPLIT_QUERIES if sid == SPLIT else STANDARD_QUERIES
            expected = [(500, "ffffffff02000e0b001704"), (1007, clock), (1514, HOME)]
            expected.extend((2221 + 507 * i, value) for i, value in enumerate(queries))
            if sid == S4:
                expected.append((4256, VOLUME))
            assert _writes(trace, cmd) == expected
        assert _writes(trace, "sync_clock") == [(0, manual)]
        move = RIGHT_BACK if sid == SPLIT else BACK
        for key, end in (("lease:expire", 650), ("lease:stop", 325)):
            assert calls[key]["call"]["mode"] == "finite_probe"
            assert calls[key]["before_release"] == 1 and calls[key]["ended_ms"] == end
        assert _writes(trace, "lease:expire") == [(0, move), (650, STOP)]
        # The held session releases its original link, then stop_all sends its own STOP.
        assert _writes(trace, "lease:stop") == [(0, move), (325, STOP), (332, STOP)]
        fault = calls["fault:link_loss"]
        assert (
            fault["intended"] and fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 507
        )
        assert _writes(trace, "fault:link_loss") == [(0, ADJUST)]
        assert calls[RECONNECT]["call"]["first_handle"] == 257
        assert calls[RECONNECT]["at_ms"] == fault["at_ms"] + 507
        subscription = 0
        for ordinal, (at, trigger, kind, uuid, _, index) in enumerate(trace.device, 1):
            if kind == "disconnect":
                assert (at, trigger, index) == (
                    fault["at_ms"] + 375,
                    "before:fault:link_loss",
                    "link_loss",
                )
                cleared = {
                    key: value
                    for ms, n, _, key, value in trace.published
                    if ms == at and n == ordinal
                }
                assert cleared["motion_bed_raw_positions"] == "[]"
                assert cleared["motion_bed_sleep_enabled"] is None
                assert cleared["motion_bed_audio_available"] is None
                assert (
                    cleared["motion_bed_right_tv" if sid == SPLIT else "motion_bed_memory_2"]
                    is False
                )
                subscription += 1
            else:
                assert (kind, uuid, index) == ("notify", FFE1, subscription)
                assert trace.operations[trigger - 1].at_ms + 7 == at
        assert subscription == 1
        # Three ticks of held back movement, then one tick before the fault.
        partial = "0a0a0b0d" if sid == SPLIT else "0a0a0e0a"
        state = _reported(
            trace, "position:after_reconnect", POSITIONS, "ffffffff02000f0e" + partial
        )
        assert state["raw_positions"] == json.dumps(list(bytes.fromhex(partial)))


@pytest.mark.parametrize(
    ("sid", "replace_reply", "stale", "divergence"),
    [
        # The second slot drives TV too on K2M. K4 right zero gravity reads slot 34.
        (S4, "ffffffff031200ab", "ffffffff031200aa", "command recall:after_reconnect write 0"),
        (
            SPLIT,
            "ffffffff031200340000",
            "ffffffff031200330000",
            "command recall:after_reconnect write 0",
        ),
        (
            IQ,
            "ffffffff01000413af0630008201010101",
            "ffffffff010004130f0630008201010101",
            "published at",
        ),
    ],
)
async def test_stale_feedback_changes_replay(
    snapshot: wire_store.Snapshot,
    sid: str,
    replace_reply: str,
    stale: str,
    divergence: str,
) -> None:
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    events = snapshot["scenarios"][sid]["info"]["device"]
    [index] = [n for n, event in enumerate(events) if event[4] == replace_reply]
    assert any(event[4] == stale for event in events[:index])
    events[index][4] = stale
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert failures[sid].startswith(divergence)


@pytest.mark.parametrize("sid", [IQ, S4, SPLIT])
def test_each_adjustment_queries_the_moving_and_released_axis(
    snapshot: wire_store.Snapshot, sid: str
) -> None:
    # SleepAdjustActivity:181-232. Only S4-N has all four adjustment pairs.
    axes = {
        "head": (0, "ffffffff050000020117a0", "ffffffff050000020257a1"),
        "back": (2, ADJUST, "ffffffff0500000204d7a3"),
        "legs": (1, "ffffffff05000002065662", "ffffffff050000020797a2"),
        "lumbar": (3, "ffffffff050000020d17a5", "ffffffff050000020e57a4"),
    }
    case = snapshot["scenarios"][sid]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        positions = [10] * 4
        for direction, change in (("up", 2), ("down", -2)):
            for axis, (slot, up, down) in axes.items():
                cmd = f"button:motion_bed_sleep_adjust_{axis}_{direction}"
                if sid != S4 and axis in {"head", "lumbar"}:
                    assert cmd not in case["commands"]
                    continue
                assert _writes(trace, cmd) == [
                    (0, up if direction == "up" else down),
                    (507, POSITIONS),
                    (1007, STOP),
                    (1114, POSITIONS),
                ]
                for offset in (507, 1114):
                    positions[slot] += change
                    reply = "ffffffff02000f0e" + bytes(positions).hex()
                    state = _reported(trace, cmd, POSITIONS, reply, offset=offset)
                    assert state["raw_positions"] == json.dumps(positions)


@pytest.mark.parametrize("sid", [IQ, S4, SPLIT])
def test_switches_and_alarm_round_trip(snapshot: wire_store.Snapshot, sid: str) -> None:
    case = snapshot["scenarios"][sid]
    speaker = sid == S4
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for cmd, frame, expected in (
            ("button:motion_bed_sync", "ffffffff0100090b011204", True),
            ("sync:off", "ffffffff0100090b001104", False),
        ):
            assert _reported(trace, cmd, frame, frame)["sync_enabled"] is expected
        for key, on, off in (
            ("night_light", "ffffffff0200110b011b04", "ffffffff0200110b001a04"),
            ("sleep", "ffffffff050000003f9710", "ffffffff050000f03fd310"),
        ):
            assert _writes(trace, f"switch:motion_bed_{key}_enabled=on") == [(0, on)]
            original = f"switch:motion_bed_{key}_enabled=off"
            refusal = case["commands"][original]
            assert refusal["intended"] and refusal["error"] == "ValueError"
            assert refusal["detail"] == "The bed has not reported this setting yet"
            assert not _writes(trace, original)
            assert _writes(trace, f"sleep_switch:{key}_off_after_status") == [(0, off)]
        for cmd, flags, sleep, night in (
            ("after_on", "010100", True, True),
            ("night_light_off", "010000", True, False),
            ("after_off", "000000", False, False),
        ):
            reply = "ffffffff02000a140000000000000000" + flags
            state = _reported(trace, f"sleep_status:{cmd}", SLEEP, reply)
            assert state["sleep_enabled"] is sleep and state["night_light_enabled"] is night

        # S4-N uses the music_1 vectors alarm-True-{} and alarm-False-{1,7}.
        # The buzzer routes repeat on Monday/Sunday in both directions.
        for name, music, buzzer, music_reply, buzzer_reply in (
            (
                "enabled",
                "ffffffff010002130106300000000101115c04",
                "ffffffff01000213010630008201010101cf04",
                "ffffffff010004131f0630000000010111",
                "ffffffff010004130f0630008201010101",
            ),
            (
                "disabled",
                "ffffffff01000213a106300082010101117f05",
                "ffffffff01000213a106300082010101016f05",
                "ffffffff01000413bf0630008201010111",
                "ffffffff01000413af0630008201010101",
            ),
        ):
            assert _writes(trace, f"set_alarm:{name}") == [(0, music if speaker else buzzer)]
            state = _reported(
                trace, f"alarm_status:{name}", HOME, music_reply if speaker else buzzer_reply
            )
            assert state["alarm_enabled"] is (name == "enabled")
            assert (state["alarm_hour"], state["alarm_minute"]) == ("06", "30")
            assert state["alarm_weekday_mask"] == (0 if speaker and name == "enabled" else 0x82)
            assert state["alarm_mode"] == 1 and state["alarm_massage"] is True
            assert state["alarm_music"] == (0x11 if speaker else 1)


@pytest.mark.parametrize("sid", [IQ, S4])
def test_memory_and_speaker_are_gated_by_reports(snapshot: wire_store.Snapshot, sid: str) -> None:
    case = snapshot["scenarios"][sid]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for slot, save, recall in (
            (1, "ffffffff050000a00a2f07", "ffffffff050000a10a2e97"),
            (2, "ffffffff050000b00be307", "ffffffff050000b10be297"),
        ):
            initial = f"button:motion_bed_memory{slot}"
            assert case["commands"][initial]["status"] == "no_writes" and not _writes(
                trace, initial
            )
            state = _reported(trace, f"program:memory{slot}", save, save)
            assert state[f"memory_{slot}"] is True
            assert _writes(trace, f"recall:memory{slot}") == [(0, recall)]
        # K2M matches AB twice (memory 2 and TV), while K1 uses A5 for TV.
        restored = _reported(trace, RECONNECT, STANDARD_QUERIES[1], "ffffffff031200ab")
        assert restored["memory_1"] is True and restored["memory_2"] is True
        assert restored["tv"] is (sid == S4)
        tv = "ffffffff05000051052a93" if sid == S4 else "ffffffff05000000051703"
        assert _writes(trace, "recall:after_reconnect") == [(0, tv)]
        if sid == S4:
            assert (
                _reported(trace, "connect", HOME, "ffffffff0100030b00")["audio_available"] is False
            )
            assert (
                _reported(trace, RECONNECT, HOME, "ffffffff0100030b01")["audio_available"] is True
            )
            assert _reported(trace, RECONNECT, VOLUME, "ffffffff0100150b03")["audio_volume"] == 3
            for button, retry, payload in (
                ("music", "music", "ffffffff0100130bff1a05"),
                ("audio_off", "off", "ffffffff0100130b001b04"),
            ):
                cmd = f"button:motion_bed_{button}"
                assert case["commands"][cmd]["intended"] and not _writes(trace, cmd)
                assert _writes(trace, f"audio:{retry}") == [(0, payload)]


def test_k4_split_and_coupled_pads_and_recalls_by_own_slot(snapshot: wire_store.Snapshot) -> None:
    case = snapshot["scenarios"][SPLIT]
    # The bed starts with only left TV saved. A recall sends the saved position
    # only once its own side and preset are saved.
    presets = [
        ("tv_left", "ffffffff05000011311a84", "ffffffff0500001f311ee4", "ffffffff050000003116d4"),
        ("tv_right", "ffffffff050000003256d5", "ffffffff05000020324f15", "ffffffff05000021324e85"),
        (
            "zero_gravity_left",
            "ffffffff05000000339715",
            "ffffffff05000030338315",
            "ffffffff05000031338285",
        ),
        (
            "zero_gravity_right",
            "ffffffff0500000034d6d7",
            "ffffffff0500004034e717",
            "ffffffff0500004134e687",
        ),
    ]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for key in ("head_up", "head_down"):
            assert case["commands"][key]["intended"] and not _writes(trace, key)
        for key, move in (
            ("left_back", BACK),
            ("right_back", RIGHT_BACK),
            ("back", "ffffffff05000000351717"),
            ("left_legs", "ffffffff050000000116c0"),
            ("right_legs", "ffffffff05000000065702"),
            ("legs", "ffffffff050000003796d6"),
        ):
            assert _writes(trace, f"cover:motion_bed_{key}_open") == [(0, move), (1007, STOP)]
        initial = _reported(trace, "connect", SPLIT_QUERIES[0], "ffffffff031200310000")
        assert initial["left_tv"] is True and initial["right_tv"] is False
        for key, before, edit, after in presets:
            assert _writes(trace, f"button:motion_bed_split_{key}") == [(0, before)]
            state = _reported(trace, f"program:{key}", edit, edit + "0000")
            action, side = key.rsplit("_", 1)
            assert state["left_tv"] is (key != "tv_left") and state["right_tv"] is True
            assert state[f"{side}_{action}"] is (key != "tv_left")
            assert _writes(trace, f"recall:{key}") == [(0, after)]
        final = _reported(trace, RECONNECT, SPLIT_QUERIES[3], "ffffffff031200340000")
        assert final["left_tv"] is False and final["right_tv"] is True
        assert final["left_zero_gravity"] is True and final["right_zero_gravity"] is True
        assert _writes(trace, "recall:after_reconnect") == [(0, "ffffffff0500004134e687")]
