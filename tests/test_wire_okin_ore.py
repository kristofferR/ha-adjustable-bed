"""The older ORE remote's literal presses, releases and recall-only slots."""

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_ore import Ore, build

SID = "okin_ore"
SERVICE = "00001000-0000-1000-8000-00805f9b34fb"
WRITE = "00001001-0000-1000-8000-00805f9b34fb"
SAVE_ERROR = "Contract Test Bed does not support saving memory presets."

# The 13 pre-v5 codec literals overlap this set. Key meanings come from
# okin_ore before the codec split (v5.0.0b5), plus Lounge in b6.
STOP = "a55adf00002000"
PRESS = {
    "head_up": "a55ade00002001",
    "head_down": "a55add00002002",
    "back_up": "a55ada00002005",
    "back_down": "a55ad900002006",
    "legs_up": "a55adc00002003",
    "legs_down": "a55adb00002004",
    "lumbar_up": "a55ad800002007",
    "lumbar_down": "a55ad700002008",
    "preset_zero_g": "a55a7f00002060",
    "preset_lounge": "a55a7e00002061",
    "preset_tv": "a55a7d00002062",
    "preset_anti_snore": "a55a7c00002063",
    "memory_recall_1": "a55a7b00002064",
    "memory_recall_2": "a55a7a00002065",
    "preset_flat": "a55a7900002066",
}
TAP = {
    "massage_head_up": "a55abf00002020",
    "massage_head_down": "a55abe00002021",
    "massage_foot_up": "a55aaf00002030",
    "massage_foot_down": "a55aae00002031",
    "lights_toggle": "a55a5f00002080",
    "massage_toggle": "a55a5e00002081",
    "massage_mode_step": "a55a5d00002082",
    "massage_wave_next": "a55a6f00002070",
    "massage_wave_previous": "a55a6e00002071",
    "massage_intensity_up": "a55a4900002096",
    "massage_intensity_down": "a55a4800002097",
}


def test_only_the_acknowledged_legacy_writer_matches() -> None:
    layout = {"services": {SERVICE: [WRITE]}, "properties": {"*": ["write-without-response"]}}
    route = Route(SID, None, "other-label", layout, {})
    assert build(route) is None
    layout["properties"][WRITE] = ["write"]
    assert build(route) is not None
    assert build(Route(SID, "glideaway", SID, layout, {})) is None
    layout["properties"] = {"*": ["write"], WRITE: []}
    assert build(route) is None
    layout["properties"].clear()
    assert build(route) is not None
    layout["services"] = {"other": [WRITE]}
    assert build(route) is None


def test_press_requires_release_and_only_known_failures_are_intended() -> None:
    bed = Ore()
    notify = Mock()
    with pytest.raises(ValueError, match="checksum"):
        bed.respond("write", WRITE, bytes.fromhex("a55adf00002001"), 0, notify)
    bed.respond("write", WRITE, bytes.fromhex(PRESS["back_up"]), 7, notify)
    with pytest.raises(ValueError, match="before STOP"):
        bed.respond("write", WRITE, bytes.fromhex(TAP["lights_toggle"]), 14, notify)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 14, notify)
    loss = ("fault:link_loss", "ConnectionError", "GATT link lost during write")
    assert bed.intended(*loss, declared=True) is None
    bed.respond("disconnect", "-", b"", 17, notify)
    assert bed.intended(*loss, declared=True)
    assert bed.intended(*loss, declared=False) is None
    assert (
        bed.intended("memory_program_1", "ServiceValidationError", SAVE_ERROR, declared=True)
        is None
    )
    assert (
        bed.intended("memory_recall_1", "ServiceValidationError", SAVE_ERROR, declared=False)
        is None
    )
    assert (
        bed.intended("memory_program_2", "ServiceValidationError", "bad slot", declared=False)
        is None
    )
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
def test_acknowledged_keys_and_interrupted_stop(instant: int) -> None:
    snapshot = wire_store.load(family=SID)
    case = snapshot["scenarios"][SID]
    wire_store.require_full(case)
    info = case["info"]
    delta = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["time_controls"] == [] and not trace.published
    assert info["setup"]["gatt"] == {
        "services": [[SERVICE, [WRITE]]],
        "properties": {WRITE: ["write"]},
    }
    writes = defaultdict(list)
    for op in trace.operations:
        assert op.characteristic == WRITE and op.kind is True
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert {op.payload.hex() for op in trace.operations} == {STOP, *PRESS.values(), *TAP.values()}
    for name, frame in PRESS.items():
        assert writes[name] == [(0, frame), (7, STOP)]
    for name, frame in TAP.items():
        assert writes[name] == [(0, frame)]
    for slot in (1, 2):
        row = commands[f"memory_program_{slot}"]
        assert row["error"] == "ServiceValidationError" and row["detail"] == SAVE_ERROR
        assert row["intended"] and not row["writes"]
    up, down = TAP["massage_head_up"], TAP["massage_head_down"]
    assert writes["probe:head_massage_toggle"] == [(0, up), (7, up), (14, down), (21, down)]

    back = PRESS["back_up"]
    assert writes["stop:back_open"] == [(0, back), (7, STOP), (300, STOP)]
    for name, deadline in (("lease:expire", 5), ("lease:stop", 3)):
        row = commands[name]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["ended_ms"], row["before_release"]) == (deadline, 1)
    assert writes["lease:expire"] == [(0, back), (7, STOP)]
    assert writes["lease:stop"] == [(0, back), (3, STOP), (10, STOP)]
    fault = commands["fault:link_loss"]
    assert (fault["error"], fault["detail"]) == ("ConnectionError", "GATT link lost during write")
    assert fault["intended"] and fault["elapsed_ms"] == 14
    assert writes["fault:link_loss"] == [(0, back), (7, STOP)]
    # Explicit STOP cancels the first submission. Link loss interrupts the release instead.
    interrupted = delta.get("interrupted_writes", info["interrupted_writes"])
    assert [
        (trace.operations[i - 1].command, trace.operations[i - 1].payload.hex(), at)
        for i, at in interrupted
    ] == [
        ("lease:stop", back, commands["lease:stop"]["at_ms"] + 3),
        ("fault:link_loss", STOP, fault["at_ms"] + 14),
    ]
    assert trace.device == [
        [fault["at_ms"] + 10, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert commands["reconnect:fault:link_loss"]["handles"] == [[258, WRITE]]
    assert writes["after_reconnect:back_up"] == [(0, back), (7, STOP)]


def test_replay_detects_another_press_in_place_of_release() -> None:
    snapshot = wire_store.load(family=SID)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        snapshot["scenarios"][SID]["commands"]["lease:expire"]["writes"][-1][3] = PRESS["back_up"]
        failure = runner.run(wire_snapshot.replay(snapshot, require_full=True))[SID]
        assert "command lease:expire write 1" in failure
