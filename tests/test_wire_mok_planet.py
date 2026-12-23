"""Pin the two-way Mok Planet replay to the frames of 莫克星球 1.0.1."""

from collections import defaultdict
from zlib import crc32

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.mok_planet import _Bed
from tests.mok_planet_vectors import VECTORS

WRITE, NOTIFY = (f"0000{char}-0000-1000-8000-00805f9b34fb" for char in ("ffe9", "ffe4"))
SNAPSHOT = wire_store.load(family="mok_planet")
SILENT = "mok_planet:silent"


def control(name: str) -> bytes:
    """A vector's message and content, which its sequence number does not change."""
    return bytes.fromhex(VECTORS[name][1])[13:-8]


@pytest.mark.parametrize("sid", SNAPSHOT["scenarios"])
@pytest.mark.parametrize("instant", [0, 1])
def test_every_command(sid: str, instant: int) -> None:
    case = SNAPSHOT["scenarios"][sid]
    wire_store.require_full(case)
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    frames: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
    buffer, start, free, sequence = b"", 0, 0, 0
    for op in wire_contract.timeline(case, SNAPSHOT["chars"], instant).operations:
        if op.kind == "notify":
            assert (op.characteristic, op.command) in [
                (NOTIFY, "connect"), (NOTIFY, "reconnect:fault:link_loss"),
            ]
            continue
        assert (op.characteristic, op.kind) == (WRITE, sid == SILENT)
        if buffer:
            assert op.at_ms == start + 37  # A virtual write takes 7 ms, then the 30 ms gap.
        else:
            start = op.at_ms
        buffer += op.payload
        if not buffer.endswith(b"$_@-"):
            assert len(op.payload) == 20
            continue
        # One counter for the whole session, across the reconnect.
        head = bytes.fromhex("0101000000000200010000") + sequence.to_bytes(2) + buffer[13:-8]
        assert buffer == head + crc32(head).to_bytes(4) + b"$_@-"
        assert start >= free or op.command.startswith("reconnect")
        frames[op.command].append((start - commands[op.command]["at_ms"], buffer[13:-8]))
        # Without a reply, the next frame waits 555 ms, or 550 after the shorter demonstration frame.
        free = op.at_ms + 7 + ({26: 555, 24: 550}[len(buffer)] if sid == SILENT else 0)
        sequence, buffer = (sequence + 1) % 127, b""
    assert not buffer

    def sent(name: str) -> list[bytes]:
        return [frame for _, frame in frames[name]]

    for section in ("back", "legs"):
        for direction in ("up", "down"):
            begin, end = frames[f"hold_{section}_{direction}"]
            assert (begin[1], end[1]) == (
                control(f"{section}_{direction}"), control(f"{section} release"),
            )
            assert end[0] - begin[0] == 1000
    assert {key for key in commands if key.startswith("cover:")} == {
        f"cover:{section}_{action}" for section in ("back", "legs") for action in ("open", "close", "stop")
    }
    for name in ("comfort", "sit_up", "sleep_aid", "stretch"):
        assert sent(f"button:mok_planet_{name}") == [control(name)]
    assert sent("preset_reading") == [control("reading")]
    assert sent("preset_flat") == [control("flat")]
    assert sent("stop:after_mode") == [control("stop after a mode")]
    assert sent("stop:after_legs") == [control("stop after legs")]
    assert sent("stop:after_back") == [control("back release")]
    begin, end = frames["button:mok_planet_anti_snore_demo"]
    assert (begin[1], end[1]) == (control("demo start"), control("demo stop"))
    assert end[0] - begin[0] == 30_000
    # A renewed hold still starts once and ends once.
    assert sent("lease:expire") == [control("back_up"), control("back release")]
    assert sent("lease:stop") == [control("back_up"), *[control("back release")] * 2]
    assert sent("fault:link_loss") == [control("back_up")]
    assert sent("reconnect:fault:link_loss") == [control("back release")]
    # STOP waits for the reply to the press before it, however short the press.
    (begin_ms, _), (end_ms, stop) = frames["short_tap"]
    assert stop == control("back release") and end_ms - begin_ms == (599 if sid == SILENT else 44)


def _write(bed: _Bed, name: str, at_ms: int) -> None:
    frame = bytes.fromhex(VECTORS[name][1])
    for index, start in enumerate(range(0, len(frame), 20)):
        bed.respond("write", WRITE, frame[start : start + 20], at_ms + 30 * index, lambda *_: None)


@pytest.mark.parametrize(("replies", "steps", "problem"), [
    (True, (("back_up", 0), ("legs_up", 100)), "sequence"),
    (True, (("back_up", 0), ("legs release", 100)), "sequence"),
    (False, (("back_up", 0), ("back release", 100)), "did not wait"),
])
def test_the_model_refuses_what_the_app_never_does(replies, steps, problem) -> None:
    bed = _Bed(replies)
    bed.respond("subscribe", NOTIFY, b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match=problem):
        for name, at_ms in steps:
            _write(bed, name, at_ms)


def test_the_model_refuses_a_movement_left_running() -> None:
    bed = _Bed(True)
    bed.respond("subscribe", NOTIFY, b"", 0, lambda *_: None)
    _write(bed, "back_up", 0)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 100, lambda *_: None)
    _write(bed, "back release", 200)
    bed.respond("before", "-", b"", 300, lambda *_: None)
