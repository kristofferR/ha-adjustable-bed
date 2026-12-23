"""Exercise both SIMMONS+ remotes at both replay instants, and the receiver's own checks."""

import pytest

from scripts import wire_beds, wire_contract, wire_inputs, wire_store
from tests.simmons_plus_vectors import ALARMS, KEYS, POLL, SNORE_RESPONSE

WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
CLOCK = "e780017e0b1709051ecb"


@pytest.mark.parametrize("instant", (0, 1))
def test_every_remote_sets_the_clock_first_and_releases_each_hold(instant):
    snapshot = wire_store.load(family="simmons_plus")
    for sid, case in snapshot["scenarios"].items():
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        writes = [op for op in run.operations if op.kind is False]
        frames = {op.payload.hex() for op in writes}
        full = sid != "simmons_plus"
        assert writes[0].payload.startswith(b"\xe7\x80\x01")
        assert ALARMS[2][1] in frames
        assert (SNORE_RESPONSE in frames) is not full
        assert (POLL in frames) is (sid == "simmons_plus:full")
        assert {KEYS[key] in frames for key in ("tv", "lull", "light", "memory")} == {full}
        for command, last in (("lease:expire", 2000), ("lease:stop", 2050)):
            held = [op for op in writes if op.command == command]
            refreshes = [op for op in held if op.payload.hex() == KEYS["head_down"]]
            assert [op.at_ms - held[0].at_ms for op in refreshes][:20] == list(range(0, 2000, 100))
            released = held[len(refreshes):]
            assert {op.payload.hex() for op in released} == {KEYS["release"]}
            assert last <= released[0].at_ms - held[0].at_ms <= last + 10


def _bed(sid="simmons_plus:full"):
    scenario, layout = wire_inputs.case(sid)
    recipe = wire_beds.create("simmons_plus", None, sid, layout, scenario.entry_data)
    assert recipe is not None
    replies: list[bytes] = []

    def write(frame: str, at: int = 0) -> None:
        recipe.bed.respond("write", WRITE, bytes.fromhex(frame), at, lambda _, data: replies.append(data))

    return recipe.bed, write, replies


def test_the_receiver_reports_what_a_key_changed():
    bed, write, replies = _bed()
    bed.respond("subscribe", NOTIFY, b"", 0, lambda *_: None)
    for key in ("light", "lull"):
        write(KEYS[key])
        write(KEYS["release"])
    write(POLL)
    assert replies == [bytes.fromhex("a50b0004b00200020000000101000000012c")]


@pytest.mark.parametrize("frames", [
    [POLL],  # before the subscription
    [KEYS["flat"], KEYS["zero_g"]],  # the first key was never released
    [KEYS["head_up"], KEYS["head_up"]],  # refreshed without the 100 ms pause
    ["04020000000500"],  # a combined motor word
    [SNORE_RESPONSE],  # the full remote has its own key
    [CLOCK[:-2] + "cc"],
    [ALARMS[1][1][:-2] + "ea"],
])
def test_the_receiver_refuses_what_the_app_never_sends(frames):
    _, write, _ = _bed()
    for frame in frames[:-1]:
        write(frame)
    with pytest.raises(ValueError):
        write(frames[-1])


def test_the_receiver_notices_a_key_left_down():
    bed, write, _ = _bed()
    write(KEYS["head_up"])
    with pytest.raises(ValueError):
        bed.respond("before", "-", b"", 0, lambda *_: None)
