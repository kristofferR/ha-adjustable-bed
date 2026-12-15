"""LowRider wire replay against the independent handler literals."""

import pytest

from scripts import wire_contract, wire_store
from tests.lowrider_vectors import FRAMES


@pytest.mark.parametrize("sid", ["lowrider", "lowrider:write"])
def test_all_frames_use_the_last_matching_c002_on_both_clocks(sid: str) -> None:
    snapshot = wire_store.load(family="lowrider")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case, snapshot)
    info = case["info"]
    assert set(info["gatt_services"].values()) == {"12345678-ff02-1000-8000-00805f9b34fb"}
    for instant in (0, 1):
        run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
        assert not run.device
        assert {op.payload.hex() for op in run.operations} == set(FRAMES.values())
        for op in run.operations:
            assert op.characteristic == "0000c002-0000-1000-8000-00805f9b34fb"
            assert op.kind is (sid == "lowrider:write")
        for action, release_ms in (("lease:expire", 2000), ("lease:stop", 1375)):
            start = case["commands"][action]["at_ms"]
            assert [
                (op.at_ms - start, op.payload.hex())
                for op in run.operations
                if op.command == action
            ] == [(0, FRAMES["head_up"]), (release_ms, FRAMES["head_up_release"])]
