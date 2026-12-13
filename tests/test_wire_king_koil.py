"""King Koil P1 composite actions, fragmented parser input and alarm commits."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import wire_calls
from scripts import wire_snapshot as wire
from scripts.wire_beds.suta_king_koil import KingKoil


def test_p1_uses_exact_message_boundaries() -> None:
    bed = KingKoil("tx", "rx")
    received = []

    def write(text: str) -> None:
        bed.respond("write", "tx", (text + "\r\n").encode(), 0, lambda uuid, frame: received.append((uuid, frame)))

    write("AT+GETSYSTEM=VERSION")
    assert received == [("rx", c) for c in (b"+OK:Ver", b"sion=1.2", b"\r", b"\n")]
    write("AT+GA")
    assert received[-2:] == [("rx", b"+OK:GA=0007300101\r\n"), ("rx", b"+OK:GA=0607300101\r\n")]
    with pytest.raises(ValueError, match="inactive"):
        write("AT+MASS=BOTH HEAD LV00")
    with pytest.raises(ValueError, match="01"):
        write("AT+CA=00073000")


async def test_steps_stop_on_first_error() -> None:
    ran = []

    async def run(value: str) -> None:
        ran.append(value)
        if value == "b":
            raise ValueError("blocked")


    controller = SimpleNamespace(apply=run)
    start = wire.FakeClock().local_start
    call = {"steps": [{"method": "apply", "args": [v], "kwargs": {}} for v in "abc"]}
    with pytest.raises(ValueError, match="blocked"):
        await wire_calls.resolve(controller, call, start)(controller)
    assert ran == ["a", "b"]
    with pytest.raises(ValueError, match="empty"):
        wire_calls.resolve(controller, {"steps": []}, start)


def test_deferred_alarm_state_and_grouped_steps_are_replayable(monkeypatch) -> None:
    data = json.loads(wire.SNAPSHOT_PATH.read_text())
    sid = "suta_king_koil"
    case = data["scenarios"][sid]
    data["scenarios"] = {sid: case}
    commands = case["commands"]
    mode = commands["select:suta_king_koil_massage_mode=Mode 2"]
    assert [step["method"] for step in mode["call"]["steps"]] == ["set_step", "set_mode"]
    assert mode["step_starts"] == [[0, 0], [307, 3]]
    assert [row[0] for row in commands["probe:both_zones"]["writes"][2:]] == list(range(714, 965, 50))
    denied = commands["probe:inactive_mode"]
    assert denied["step_starts"][-1] == [614, 6] and denied["intended"]
    info = case["info"]
    for run, day, local in ((info, "5,", "2601020304"), (info["second"], "4,", "2607160220")):
        samples = run["published"]
        assert any(key == "version_raw" and val == "1.2\r\n" for _, _, _, key, val in samples)
        assert any(key == "date_raw" and val == local for _, _, _, key, val in samples)
        alarms = [val for _, _, _, key, val in samples if key == "alarms_raw"]
        assert alarms[0] == {"07300101": "0,6,"}
        assert alarms[-2]["06450001"] == day
        assert alarms[-1]["06450101"] == "0,1,5,"
    forbidden = Mock(side_effect=AssertionError("used the capture plan"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    assert asyncio.run(wire.replay(data, require_full=True)) == {}
    mode["call"]["steps"][1]["args"][0] = "Mode 4"
    assert sid in asyncio.run(wire.replay(data, require_full=True))
    forbidden.assert_not_called()
