"""Alya's diagnostic-only feedback and the three clock and alarm encodings."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_snapshot as wire
from scripts import wire_store
from scripts.wire_beds.alya import Alya


def test_sino_toggle_acts_once_per_press_and_reports_two_fragments() -> None:
    bed = Alya("cb_2")
    replies = []

    def write(packet):
        bed.respond("write", bed.write, bytes.fromhex(packet), 0, lambda _, frame: replies.append(frame))

    for _ in range(4):
        write("e6fe16000100000004")
    write("e6fe16000000000005")
    write("e6fe16030000000002")
    assert [len(value) for value in replies] == [20, 3]
    assert replies[0][:3] == bytes.fromhex("f4fe16")
    assert replies[0][11:13] == b"\0\0"
    write("e6fe16000100000004")
    write("e6fe16000000000005")
    write("e6fe16030000000002")
    assert min(replies[2][11:13]) > 0
    with pytest.raises(ValueError, match="Sino"):
        write("e6fe16000100000005")


def test_dacheng_and_cb24_use_different_side_defaults() -> None:
    packet = bytes.fromhex("05020000000101")
    side_a = Alya("dacheng_5")
    side_a.respond("write", side_a.write, packet, 100, Mock())
    assert side_a.motor == 1
    both = Alya("cb24_5")
    with pytest.raises(ValueError, match="bed side"):
        both.respond("write", both.write, packet, 100, Mock())


def test_alarm_reports_survive_replay_without_capture_code(monkeypatch) -> None:
    snapshot = wire_store.load(family="alya")
    alarms = {
        "alya:cb_2": "ed8003062d800d0000000000000000cf",
        "alya:cb24_4": "07050001062d000100",
        "alya:cb24_5": "070580020645000100",
        "alya:dacheng_5": "070500020645000101",
    }
    snapshot["scenarios"] = {key: snapshot["scenarios"][key] for key in alarms}
    for key, expected in alarms.items():
        case = snapshot["scenarios"][key]
        later = case["info"]["second"]["commands"]
        assert set(later) == {"sync_clock", "clock_alarm:weekly", "clock_alarm:once"}
        for commands in (case["commands"], later):
            assert commands["clock_alarm:once"]["writes"][1][3] == expected
    forbidden = Mock(side_effect=AssertionError("used capture code"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    sid = "alya:cb24_5"
    last = snapshot["scenarios"][sid]["info"]["device"][-1]
    assert last[4] == "000c0000800206450001"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, require_full=True)) == {}
        last[4] = "000c0000800222180001"
        failure = runner.run(wire.replay(snapshot, [sid], require_full=True))[sid]
        assert "published" in failure and "diagnostic" in failure
    forbidden.assert_not_called()
