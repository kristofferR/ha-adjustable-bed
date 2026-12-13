"""Morpheus Bed 1.0.0 P1 wire vectors and synthetic status transitions."""

import asyncio
from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.morpheus import Morpheus

_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_STATUS = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_SNAPSHOT = wire_store.SNAPSHOT_DIR / "morpheus.json"


def test_massage_reports_follow_controls_and_elapsed_time() -> None:
    bed, notify = Morpheus(), Mock()

    def send(frame: str, at: int) -> None:
        assert bed.respond("write", _WRITE, bytes.fromhex(frame), at, notify) == b""

    send("00b0", 0)
    bed.respond("subscribe", _STATUS, b"", 0, notify)
    notify.assert_not_called()
    # rx_massage_single: 600 raw units, intensity 4, mode 6.
    send("00b0", 0)
    notify.assert_called_once_with(_STATUS, bytes.fromhex("a50b0e0102580406000000000000000000"))

    # timerSwitch, strengthAdd and waveReduce. No unsolicited command acknowledgment.
    send("05020000020001", 0)
    send("050200000c0001", 1)
    send("05020400000001", 2)
    assert notify.call_count == 1
    send("00b0", 1000)
    notify.assert_called_with(_STATUS, bytes.fromhex("a50b0e0104af0503000000000000000000"))
    send("00b0", 1_200_000)
    notify.assert_called_with(_STATUS, bytes.fromhex("a50b0e0100000503000000000000000000"))


def test_clock_and_alarm_accept_frozen_vectors_and_reject_mutation() -> None:
    bed, notify = Morpheus(), Mock()

    def send(frame: str) -> None:
        assert bed.respond("write", _WRITE, bytes.fromhex(frame), 0, notify) == b""

    bed.respond("subscribe", _STATUS, b"", 0, notify)
    send("07040002173b3a1c01")  # clock_sunday
    assert bed.clock == datetime(2028, 1, 2, 23, 59, 58)
    with pytest.raises(ValueError, match="clock weekday"):
        send("07040102173b3a1c01")
    send("00c0")
    notify.assert_called_once_with(_STATUS, bytes.fromhex("a50c0e010403071e000100000000000000"))

    send("07053e01071e000001")  # alarm
    send("00c0")
    saved = bytes.fromhex("a50c0e013e01071e000100000000000000")
    notify.assert_called_with(_STATUS, saved)
    with pytest.raises(ValueError, match="alarm flag or selector"):
        send("07053e01071e000201")
    send("00c0")
    notify.assert_called_with(_STATUS, saved)
    send("07050600160f000101")  # alarm_off
    send("00c0")
    notify.assert_called_with(_STATUS, bytes.fromhex("a50c0e010600160f000000000000000000"))
    bed.respond("disconnect", "-", b"", 0, notify)
    notify.reset_mock()
    send("00c0")
    notify.assert_not_called()


@pytest.mark.parametrize(("instant", "clock", "once", "repeat"), [
    (0, "070405020304051a01", "070540020300000001", "40"),
    (1, "070404100213381a07", "070510020300000001", "10"),
])
def test_startup_lease_endings_and_status_publications(
    instant: int, clock: str, once: str, repeat: str,
) -> None:
    data = wire_store.load(_SNAPSHOT)
    case = data["scenarios"]["morpheus"]
    commands = case["commands"]
    stream = wire_contract.timeline(case, data["chars"], instant)
    assert stream.operations[0] == (0, "connect", _STATUS, "notify", b"")
    assert all(op.characteristic == _WRITE and op.kind is False for op in stream.operations[1:])

    def writes(name: str) -> list[tuple[int, str]]:
        start = commands[name]["at_ms"]
        return [(op.at_ms - start, op.payload.hex()) for op in stream.operations if op.command == name]

    # The +200 ms massage query takes the shared slot before the +500 ms clock retry.
    assert writes("connect")[1:] == [(0, clock), (200, "00b0"), (500, "00b0")]
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        motion = [(at, "05020000000101") for at in range(0, deadline, 300)]
        stop = [(deadline + 100, "05020000000000")]
        if end == "stop":
            # The lease helper also calls explicit STOP after the release has completed.
            stop.append((deadline + 200 + data["capture"]["write_ms"], "05020000000000"))
        assert commands[name]["ended_ms"] == deadline
        assert commands[name]["before_release"] == len(motion)
        assert writes(name) == motion + stop

    # The live disable preserves the alarm selected by the previous write.
    enabled = bytes.fromhex(writes("set_alarm:True")[0][1])
    disable = writes("set_alarm:False")
    assert disable[0] == (0, "00c0")
    assert bytes.fromhex(disable[1][1]) == enabled[:7] + b"\x01\x01"

    assert writes("probe:alarm_once") == [
        (0, once), (300, once), (500, "00c0"), (600, "00c0"), (700, "00c0"),
    ]
    assert len(stream.device) > 1
    for at, trigger, kind, uuid, _, subscription in stream.device:
        op = stream.operations[trigger - 1]
        assert (kind, uuid, subscription) == ("notify", _STATUS, 0)
        assert op.payload in (b"\x00\xb0", b"\x00\xc0")
        assert at == op.at_ms + data["capture"]["write_ms"]

    def publications(ordinal: int) -> dict:
        return {key: value for _, n, kind, key, value in stream.published if n == ordinal and kind == "state"}

    assert stream.device[0][4] == "a50b0e0102580406000000000000000000"
    assert publications(1) == {
        "massage_active": True, "massage_timer": 10, "massage_intensity": 4, "massage_mode": 3,
    }
    assert stream.device[-2][4] == f"a50c0e01{repeat}020300000100000000000000"
    assert publications(len(stream.device) - 1) == {
        "alarm_enabled": True, "alarm_time": "03:00", "alarm_weekdays": [], "alarm_wake_action": "reading",
    }
    assert stream.device[-1][4] == "a50b0e0100000406000000000000000000"
    assert publications(len(stream.device)) == {
        "massage_active": False, "massage_timer": 0, "massage_intensity": 4, "massage_mode": 3,
    }


def test_file_only_replay_detects_an_altered_massage_report(monkeypatch: pytest.MonkeyPatch) -> None:
    data = wire_store.load(_SNAPSHOT)
    forbidden = Mock(side_effect=AssertionError("used capture inputs during replay"))
    monkeypatch.setattr(wire.wire_beds, "create", forbidden)
    for name in ("plan_commands", "capture_client", "load_inputs"):
        monkeypatch.setattr(wire, name, forbidden)

    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(data, require_full=True)) == {}
        data["scenarios"]["morpheus"]["info"]["device"][0][4] = "a50b0e0102580506000000000000000000"
        assert "published" in runner.run(wire.replay(data, require_full=True))["morpheus"]
    forbidden.assert_not_called()
