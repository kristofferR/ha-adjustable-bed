"""OKIN Motion Bed's write-only frames, release order and file-only replay."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_snapshot as wire
from scripts import wire_store
from scripts.wire_beds.okin_motionbed import NOTIFY, WRITE, OkinMotionBed

# Final bytes from the frozen report's exhaustive command table, not the integration.
REPORT = {
    "back_up": "e5fe160000000105",
    "back_down": "e5fe160000000204",
    "middle_up": "e5fe160000000501",
    "middle_down": "e5fe160000000afc",
    "legs_up": "e5fe160000000402",
    "legs_down": "e5fe1600000008fe",
    "release": "e5fe160000000006",
    "flat": "e5fe1621000002e3",
    "zero_g": "e5fe1621000001e4",
    "memory_1": "e5fe1621000004e1",
    "memory_2": "e5fe1621000006df",
    "preset_stop": "e5fe1621000000e5",
    "save_1": "e5fe1620000014d2",
    "save_2": "e5fe1620000016d0",
    "light_0": "e5fe1631000000d5",
    "light_1": "e5fe1631000001d4",
}
SID = "okin_motionbed"


def _send(bed: OkinMotionBed, frame: str, now_ms: int = 0, uuid: str = WRITE) -> None:
    bed.respond("write", uuid, bytes.fromhex(frame), now_ms, Mock(side_effect=AssertionError("notified")))


def test_every_report_frame_decodes_and_tracks_state() -> None:
    bed = OkinMotionBed()
    bed.respond("subscribe", NOTIFY, b"", 0, Mock())
    for index, (action, frame) in enumerate(REPORT.items()):
        assert sum(bytes.fromhex(frame)) % 256 == 255
        _send(bed, frame, index)
        assert bed.log[-1] == (index, action)
    assert (bed.motion, bed.preset, bed.light, bed.saved) == (None, None, 1, {1, 2})
    _send(bed, REPORT["legs_down"])
    _send(bed, REPORT["memory_2"])
    assert (bed.motion, bed.preset) == ("legs_down", "memory_2")
    bed.respond("disconnect", "-", b"", 0, Mock())
    assert (bed.motion, bed.preset, bed.subscribed) == (None, None, False)


@pytest.mark.parametrize(
    ("frame", "uuid", "match"),
    [
        ("e5fe160000000106", WRITE, "checksum"),
        ("e5fe16ffffffff0a", WRITE, "not an OKIN"),  # dead getAM_Data query
        ("e5fe1621000003e2", WRITE, "unknown"),
        ("e5fe1600000105", WRITE, "not an OKIN"),
        (REPORT["back_up"], NOTIFY, "FFE9"),
    ],
)
def test_altered_commands_are_rejected(frame: str, uuid: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _send(OkinMotionBed(), frame, uuid=uuid)


def _frames(row: dict) -> list[tuple[int, str, int, int]]:
    return [(at, frame, count, gap) for at, char, response, frame, count, gap in row["writes"]
            if char == "0000ffe9" and response is True]


def test_snapshot_holds_refresh_and_release_in_report_order() -> None:
    commands = wire_store.load(family=SID)["scenarios"][SID]["commands"]
    for axis in ("back", "middle", "legs"):
        for way in ("up", "down"):
            held = _frames(commands[f"hold_{axis}_{way}"])
            assert held[0][1] == REPORT[f"{axis}_{way}"] and held[0][3] >= 200
            assert held[-1][1] == REPORT["release"] and held[-1][2] == 1
    for name, action in (("preset_flat", "flat"), ("memory_program_2", "save_2"),
                         ("switch:motionbed_light=on", "light_0")):
        assert _frames(commands[name]) == [(0, REPORT[action], 1, 0)]
    expire, stop = commands["lease:expire"], commands["lease:stop"]
    assert _frames(expire)[0][1] == _frames(stop)[0][1] == REPORT["back_up"]
    assert _frames(expire)[-1] == (2000, REPORT["release"], 1, 0)
    assert expire["ended_ms"] == 2000 and stop["ended_ms"] == 1375
    # STOP releases the gesture, then the global STOP adds the preset STOP.
    assert [row[1] for row in _frames(stop)[1:]] == [REPORT["release"], REPORT["preset_stop"]]


def test_file_only_replay_detects_a_changed_frame(monkeypatch) -> None:
    snapshot = wire_store.load(family=SID)
    forbidden = Mock(side_effect=AssertionError("used capture code"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, require_full=True)) == {}
        release = snapshot["scenarios"][SID]["commands"]["lease:expire"]["writes"][-1]
        release[3] = REPORT["preset_stop"]
        failure = runner.run(wire.replay(snapshot, [SID], require_full=True))[SID]
        assert "lease:expire" in failure
    forbidden.assert_not_called()
