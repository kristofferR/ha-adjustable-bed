"""Wire replay of Sleep Smarter against the frozen frames, in both write modes."""

import pytest

from scripts import wire_contract, wire_store
from tests.sleep_smarter_vectors import FRAMES

_WRITE = "0000f1a1-0000-1000-8000-00805f9b34fb"


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["sleep_smarter", "sleep_smarter:write"])
def test_every_frame_its_pause_and_both_lease_endings(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="sleep_smarter")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case, snapshot)
    run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    writes = [op for op in run.operations if isinstance(op.kind, bool)]
    assert {op.kind for op in writes} == {sid.endswith(":write")}
    assert {op.characteristic for op in writes} == {_WRITE}
    clocks = {op.payload for op in writes if op.payload.startswith(b"ATCD")}
    assert clocks and {op.payload for op in writes} - clocks == set(FRAMES.values())
    # 200 ms after a write completes (7 ms here), whatever sends the next one.
    assert all(b.at_ms - a.at_ms >= 207 for a, b in zip(writes, writes[1:], strict=False))
    startup = [(op.kind, op.at_ms) for op in run.operations if op.command == "connect"]
    assert [kind if isinstance(kind, str) else "clock" for kind, _ in startup] == ["clock", "read", "notify"]
    for action, ending in (("lease:expire", ["stop"]), ("lease:stop", ["stop", "cancel"])):
        rows = [(op.at_ms, op.payload) for op in writes if op.command == action]
        assert [payload for _, payload in rows] == [FRAMES[name] for name in ("head_up", *ending)]
        if action == "lease:expire":
            assert rows[1][0] - case["commands"][action]["at_ms"] == 2000


def test_the_two_instants_send_different_clocks() -> None:
    snapshot = wire_store.load(family="sleep_smarter")
    case = snapshot["scenarios"]["sleep_smarter"]
    first, second = (
        [op.payload for op in wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7).operations
         if isinstance(op.kind, bool) and op.payload.startswith(b"ATCD")]
        for instant in (0, 1)
    )
    assert len(first) == len(second) > 1 and first != second
