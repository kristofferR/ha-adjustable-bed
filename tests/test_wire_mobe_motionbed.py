"""Pin the two-way MOBE motion bed replay to the frames and timing of the app, 1.0.13."""

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.mobe_motionbed import _Bed
from tests import mobe_motionbed_vectors as v

WRITE, NOTIFY = (f"6e40000{n}-b5a3-f393-e0a9-e50e24dcca9e" for n in (2, 3))
SNAPSHOT = wire_store.load(family="mobe_motionbed")
STUBBORN = "mobe_motionbed:stubborn"


@pytest.mark.parametrize("sid", SNAPSHOT["scenarios"])
@pytest.mark.parametrize("instant", [0, 1])
def test_every_command(sid: str, instant: int) -> None:
    case = SNAPSHOT["scenarios"][sid]
    wire_store.require_full(case)
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    frames: dict[str, list[tuple[int, str]]] = {}
    for op in wire_contract.timeline(case, SNAPSHOT["chars"], instant).operations:
        if op.kind == "notify":
            assert op.characteristic == NOTIFY
            continue
        assert (op.characteristic, op.kind) == (WRITE, False)
        frames.setdefault(op.command, []).append(
            (op.at_ms - commands[op.command]["at_ms"], op.payload.hex())
        )
    stubborn = sid == STUBBORN

    def stop(at: int) -> list[tuple[int, str]]:
        return [(at + 300 * n, v.STOP) for n in range(3 if stubborn else 1)]

    def move(control: str, duration: int) -> list[tuple[int, str]]:
        held = [(at, v.MOVES[control]) for at in range(0, duration, 300)]
        return [*held, (duration, v.RELEASE), *stop(duration + 150)]

    start = [(250 + 1500 * n, v.INIT) for n in range(3 if stubborn else 1)]
    assert frames["connect"] == frames["reconnect:fault:link_loss"] == start
    for control in v.MOVES:
        assert frames[f"hold_{control}"] == move(control, 1000)
        assert frames[control] == move(control, 600)
    assert frames["stop_all"] == stop(0)
    # A refused preset goes out once more, 700 ms after the refusal arrived.
    repeats = (0, 707) if stubborn else (0,)
    presets = {
        "flat": "preset_flat", "zero_g": "preset_zero_g", "anti_snore": "preset_anti_snore",
        "tv": "preset_tv", "memory_1": "memory_recall_1",
        "wake_up": "button:mobe_motionbed_wake_up",
    }
    assert presets.keys() == v.PRESETS.keys()
    for name, command in presets.items():
        assert frames[command] == [(at, v.PRESETS[name]) for at in repeats]
    saves = {
        "memory_1": "button:program_memory_1", "wake_up": "button:mobe_motionbed_save_wake_up",
        "zero_g": "save:zero_g", "tv": "save:tv", "anti_snore": "save:anti_snore",
    }
    assert saves.keys() == v.SAVES.keys()
    for name, command in saves.items():
        assert frames[command] == [(0, v.SAVES[name])]
    # Straight after a preset the app refuses to overwrite a factory position.
    for name in ("zero_g", "tv", "anti_snore"):
        row = f"button:mobe_motionbed_save_{name}"
        assert row not in frames and commands[row]["intended"]
    # A renewed hold runs to its new end and is released once.
    assert frames["lease:expire"] == move("back_down", 2000)
    released = move("back_down", 1375)
    assert frames["lease:stop"] == released + stop(released[-1][0] + 7)
    after_preset = 707 * len(repeats)
    assert frames["stop:during_preset"][len(repeats):] == stop(after_preset)
    assert frames["fault:link_loss"] == [(0, v.MOVES["legs_up"]), (300, v.MOVES["legs_up"])]


@pytest.mark.parametrize(("steps", "problem"), [
    ([("back_up", 300)], "before the session start"),
    ([(v.INIT, 200)], "wrong time"),
    ([(v.INIT, 250), ("back_up", 300), ("back_up", 500)], "300 ms interval"),
    ([(v.INIT, 250), ("back_up", 300), (v.STOP, 600)], "without its release"),
    ([(v.INIT, 250), ("back_up", 300), (v.RELEASE, 600), (v.STOP, 700)], "by 150 ms"),
    ([(v.INIT, 250), ("back_up", 300), (v.RELEASE, 600), ("back_up", 700)], "STOP was finished"),
    ([(v.INIT, 250), (v.SAVES["tv"][:-2] + "29", 300)], "no MOBE control"),
])
def test_the_model_refuses_what_the_app_never_does(steps, problem) -> None:
    bed = _Bed(False)
    bed.respond("subscribe", NOTIFY, b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match=problem):
        for frame, at_ms in steps:
            data = bytes.fromhex(v.MOVES.get(frame, frame))
            bed.respond("write", WRITE, data, at_ms, lambda *_: None)
