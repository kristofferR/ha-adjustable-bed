"""Wire replay of iFLEX Remote and Power Bob Plus against the frozen sequences."""

import pytest

from scripts import wire_contract, wire_store
from tests.key_remote_vectors import SEQUENCES


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["kingtronic", "kingtronic:write", "power_bob_plus", "power_bob_plus:write"])
def test_every_frame_and_both_lease_endings(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="key_remote")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case, snapshot)
    bed_type = sid.removesuffix(":write")
    sequences = SEQUENCES[bed_type]
    gap = 500 if bed_type == "kingtronic" else 0
    run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    writes = [op for op in run.operations if isinstance(op.kind, bool)]
    assert not run.device
    assert {op.payload for op in writes} == {f for sequence in sequences.values() for f in sequence}
    assert {op.kind for op in writes} == {sid.endswith(":write")}
    assert len({op.characteristic for op in writes}) == 1
    others = [(op.command, op.kind) for op in run.operations if op not in writes]
    assert others == ([("connect", "notify")] if gap else [])
    assert all(b.at_ms - a.at_ms >= gap for a, b in zip(writes, writes[1:], strict=False))
    for action, release_ms in (("lease:expire", 2000), ("lease:stop", 1375)):
        start = case["commands"][action]["at_ms"]
        rows = [(op.at_ms - start, op.payload) for op in writes if op.command == action]
        assert [payload for _, payload in rows] == sequences["head_up"]
        assert rows[1][0] == release_ms
