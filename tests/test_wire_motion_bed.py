"""Motion Bed QMS-IQ receiver and its two frozen clock captures."""

import json
from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.motion_bed import FFE1, MotionBed, build

# Literal frames in the frozen report's command rows and vectors.
CLOCK = "ffffffff0100011107450003260930bd04"  # clock-0
MOVE = "ffffffff05000000039701"  # WeitiaoW1Fragment:94
STOP = "ffffffff0500000000d700"  # WeitiaoW1Fragment:98
NIGHT_LIGHT_OFF = "ffffffff0200110b001a04"  # SmartSleepFragment:156
SLEEP_OFF = "ffffffff050000f03fd310"  # SmartSleepFragment:144
POSITIONS = "ffffffff02000f0eafbfff01"  # positions-unsigned
QUERY_POSITIONS = "ffffffff02000f0b001804"


def test_report_vectors_drive_motion_and_clock() -> None:
    bed = MotionBed()
    notify = Mock()
    bed.respond("subscribe", FFE1, b"", 0, notify)
    bed.respond("write", FFE1, bytes.fromhex(CLOCK), 1, notify)
    assert bed.clock == datetime(2026, 9, 30, 7, 45)
    bed.respond("write", FFE1, bytes.fromhex(MOVE), 8, notify)
    assert bed.moving == (0, 3)

    with pytest.raises(ValueError, match="checksum"):
        bed.respond("write", FFE1, bytes.fromhex("ffffffff0500000000d701"), 333, notify)
    assert bed.moving == (0, 3)
    bed.respond("write", FFE1, bytes.fromhex(STOP), 340, notify)
    assert bed.moving is None
    notify.assert_not_called()
    bed.respond("write", FFE1, bytes.fromhex(QUERY_POSITIONS), 345, notify)
    notify.assert_called_once_with(FFE1, bytes.fromhex("ffffffff02000f0e0a0a0b0a"))

    # A different weekday with its sum corrected must still fail semantic decoding.
    with pytest.raises(ValueError, match="weekday"):
        bed.respond("write", FFE1, bytes.fromhex("ffffffff0100011107450004260930be04"), 347, notify)
    assert bed.clock == datetime(2026, 9, 30, 7, 45)


def test_sleep_adjustment_tracks_the_wire_axis_and_stops_at_release() -> None:
    bed, notify = MotionBed(), Mock()
    bed.respond("subscribe", FFE1, b"", 0, notify)
    bed.positions[:] = bytes.fromhex(POSITIONS)[8:]

    def send(frame: str, at_ms: int) -> None:
        bed.respond("write", FFE1, bytes.fromhex(frame), at_ms, notify)

    send(QUERY_POSITIONS, 0)
    notify.assert_called_once_with(FFE1, bytes.fromhex(POSITIONS))
    # SleepAdjustActivity lines 181 and 204. Back changes C, head changes A.
    send("ffffffff0500000204d7a3", 10)
    send(QUERY_POSITIONS, 510)
    notify.assert_called_with(FFE1, bytes.fromhex("ffffffff02000f0eafbffd01"))
    send(STOP, 1010)
    send("ffffffff050000020117a0", 1020)
    send(QUERY_POSITIONS, 1520)
    notify.assert_called_with(FFE1, bytes.fromhex("ffffffff02000f0eb1bffb01"))
    send(STOP, 2020)
    send(QUERY_POSITIONS, 6020)
    notify.assert_called_with(FFE1, bytes.fromhex("ffffffff02000f0eb3bffb01"))


def test_recipe_uses_route_data_and_starts_with_fresh_state() -> None:
    gatt = {"services": {"arbitrary-service": [FFE1]}}
    route = Route("motion_bed", None, "unrelated-label", gatt, {"ble_device_name": "QMS-IQ"})
    first, second = build(route), build(route)
    assert first is not None and second is not None and first.bed is not second.bed
    assert build(Route("motion_bed", None, "motion_bed", gatt, {"ble_device_name": "TL-B"})) is None
    assert build(Route("woosa", None, "motion_bed", gatt, route.entry_data)) is None


@pytest.mark.parametrize(
    ("instant", "startup_clock", "manual_clock"),
    [
        (0, "ffffffff01000111030406052601024a04", "ffffffff01000111030435052601027904"),
        (1, "ffffffff0100011102195704260716c804", "ffffffff01000111022026042607169e04"),
    ],
)
def test_captured_transactions(instant: int, startup_clock: str, manual_clock: str) -> None:
    snapshot = wire_store.load(family="motion_bed")
    case = snapshot["scenarios"]["motion_bed"]
    calls = case["commands"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert wire_contract.missing_time_controls(case) == set()

    def writes(command: str) -> list[tuple[int, str]]:
        rows = [op for op in trace.operations if op.command == command and isinstance(op.kind, bool)]
        assert all(op.characteristic == FFE1 and op.kind is True for op in rows)
        return [(op.at_ms - rows[0].at_ms, op.payload.hex()) for op in rows]

    assert writes("connect")[1] == (507, startup_clock)
    assert writes("sync_clock") == [(0, manual_clock)]
    # Local 06:30 is identical on the wire in UTC and Kathmandu. Mon/Sun are bits 1/7.
    assert writes("set_alarm:enabled") == [(0, "ffffffff01000213010630008201010101cf04")]
    assert writes("set_alarm:disabled") == [(0, "ffffffff01000213a106300082010101016f05")]

    def report(command: str) -> tuple[str, dict[str, object]]:
        index, event = next(
            (index, event) for index, event in enumerate(trace.device, 1)
            if trace.operations[event[1] - 1].command == command
        )
        assert event[0] - trace.operations[event[1] - 1].at_ms == 7
        assert event[2:4] == ["notify", FFE1]
        return event[4], {key: value for _, num, _, key, value in trace.published if num == index}

    enabled, alarm = report("alarm_status:enabled")
    disabled, disarmed = report("alarm_status:disabled")
    assert enabled == "ffffffff010004130f0630008201010101" and disabled == "ffffffff01000413af0630008201010101"
    assert alarm["motion_bed_alarm_enabled"] is True and disarmed["motion_bed_alarm_enabled"] is False
    assert (alarm["motion_bed_alarm_hour"], alarm["motion_bed_alarm_minute"]) == ("06", "30")
    assert alarm["motion_bed_alarm_weekday_mask"] == 0x82
    positions = []
    for index, event in enumerate(trace.device, 1):
        if event[4].startswith("ffffffff02000f0e"):
            raw = list(bytes.fromhex(event[4])[8:])
            assert [json.loads(value) for _, n, _, key, value in trace.published
                    if n == index and key == "motion_bed_raw_positions"] == [raw]
            positions.append(raw)
    assert len(positions) == 16  # In motion and after STOP for eight adjustments.
    assert positions[7] == [14] * 4 and positions[-1] == [10] * 4

    _, sleep_on = report("sleep_status:after_on")
    _, sleep_off = report("sleep_status:after_off")
    for key in ("motion_bed_night_light_enabled", "motion_bed_sleep_enabled"):
        assert sleep_on[key] is True and sleep_off[key] is False
        original = f"switch:{key}=off"
        assert calls[original]["intended"] and calls[original]["error"] == "ValueError"
        assert calls[original]["detail"] == "The bed has not reported this setting yet"
        assert not writes(original)
    assert writes("sleep_switch:night_light_off_after_status") == [(0, NIGHT_LIGHT_OFF)]
    assert writes("sleep_switch:sleep_off_after_status") == [(0, SLEEP_OFF)]

    assert calls["lease:expire"]["before_release"] == calls["lease:stop"]["before_release"] == 1
    assert writes("lease:expire") == [(0, MOVE), (650, STOP)]
    assert writes("lease:stop") == [(0, MOVE), (325, STOP), (332, STOP)]
