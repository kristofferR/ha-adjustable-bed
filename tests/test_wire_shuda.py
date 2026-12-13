"""Shuda P1 alarm readback, local clock encoding and gesture release."""

from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.shuda import Shuda

WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
# Literal clock and edited-week writes and initial reports from the frozen P1 vectors.
CLOCK = "050207041a0b18020e252a00"
ENABLE = "05020705be05071e00010000"
EMPTY_SLOT_1 = "a50c0000000000000001"
ACTIVE_SLOT_2 = "a50d00ffbe0116050001"
HEAD_UP = bytes.fromhex("05 02 00 00 00 01 00")
STOP = bytes.fromhex("05 02 00 00 00 00 00")


def test_receiver_keeps_alarm_slots_independent_and_rejects_invalid_fields() -> None:
    bed = Shuda()
    notify = Mock()
    bed.respond("subscribe", NOTIFY, b"", 0, notify)

    def send(frame: str) -> None:
        bed.respond("write", WRITE, bytes.fromhex(frame), 0, notify)

    send(CLOCK)
    assert bed.clock == datetime(2026, 11, 24, 14, 37, 42)
    with pytest.raises(ValueError, match="ISO weekday"):
        send("050207041a0b18030e252a00")
    assert bed.clock == datetime(2026, 11, 24, 14, 37, 42)

    send(ENABLE)
    with pytest.raises(ValueError, match="alarm setup"):
        send("05020705be05073c00010000")  # Minute 60 instead of 30.
    notify.assert_not_called()
    send("00c0")
    notify.assert_called_once_with(NOTIFY, bytes.fromhex("a50c0000be05071e0001"))
    notify.reset_mock()
    send("00d0")
    notify.assert_called_once_with(NOTIFY, bytes.fromhex(ACTIVE_SLOT_2))

    bed.respond("write", WRITE, HEAD_UP, 0, notify)
    assert bed.active_key == "head_up"
    with pytest.raises(ValueError, match="unknown Shuda command"):
        send("05020000001000")  # An unregistered key must not release the gesture.
    assert bed.active_key == "head_up"
    bed.respond("write", WRITE, STOP, 200, notify)
    assert bed.active_key is None


@pytest.mark.parametrize(
    ("instant", "ready_clock", "manual_clock"),
    [
        (0, "050207041a01020503040500", "050207041a01020503041600"),
        # Wednesday UTC is already Thursday in Kathmandu (UTC+05:45).
        (1, "050207041a07100402133800", "050207041a07100402140d00"),
    ],
)
def test_capture_clock_and_alarm_exchange(instant: int, ready_clock: str, manual_clock: str) -> None:
    snapshot = wire_store.load(family="shuda")
    case = snapshot["scenarios"]["shuda"]
    assert case["info"]["receiver"] == "model"
    operations, reports, state = wire_contract.timeline(case, snapshot["chars"], instant)
    for command, frames in (
        ("connect", [ready_clock, "00c0", "00d0"]),
        ("sync_clock", [manual_clock]),
        ("shuda_alarm_weekdays", [ENABLE, "00c0"]),
        ("shuda_alarm_disable", ["05020706be01160500000000", "00d0"]),
    ):
        assert [(op.characteristic, op.kind, op.payload.hex()) for op in operations
                if op.command == command and op.kind != "notify"] == [
            (WRITE, True, frame) for frame in frames
        ]
    assert [(operations[trigger - 1].payload.hex(), uuid, payload) for _, trigger, _, uuid, payload, _ in reports] == [
        ("00c0", NOTIFY, EMPTY_SLOT_1),
        ("00d0", NOTIFY, ACTIVE_SLOT_2),
        ("00c0", NOTIFY, EMPTY_SLOT_1),
        ("00d0", NOTIFY, ACTIVE_SLOT_2),
        ("00c0", NOTIFY, "a50c0000be05071e0001"),
        ("00d0", NOTIFY, "a50d00ffbe0116050000"),
    ]
    for report, slot, values in (
        (1, 1, ("00:00", False, 0, "flat")),
        (2, 2, ("22:05", True, 190, "zero_g")),
        (5, 1, ("07:30", True, 190, "memory_1")),
        (6, 2, ("22:05", False, 190, "flat")),
    ):
        assert [(key, value) for _, consumed, kind, key, value in state
                if kind == "state" and consumed == report] == [
            (f"shuda_alarm_{slot}{suffix}", value)
            for suffix, value in zip(("", "_enabled", "_week", "_mode"), values, strict=True)
        ]


def test_leases_refresh_until_expiry_or_explicit_stop() -> None:
    snapshot = wire_store.load(family="shuda")
    case = snapshot["scenarios"]["shuda"]
    operations = wire_contract.timeline(case, snapshot["chars"], 0).operations
    for end, deadline, stops in (("expire", 2000, [2000]), ("stop", 1375, [1375, 1382])):
        command = f"lease:{end}"
        row = case["commands"][command]
        ticks = range(0, deadline, 200)
        assert (row["ended_ms"], row["before_release"]) == (deadline, len(ticks))
        # The lease harness invokes stop_all outside the scheduler context, after cleanup.
        expected = [(t, HEAD_UP) for t in ticks] + [(t, STOP) for t in stops]
        assert [(op.at_ms - row["at_ms"], op.characteristic, op.kind, op.payload)
                for op in operations if op.command == command] == [
            (t, WRITE, True, frame) for t, frame in expected
        ]
