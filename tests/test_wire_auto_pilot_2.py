"""Pin both directions, clock instants and selection-dependent timing."""

from collections import defaultdict

from custom_components.adjustable_bed.codec import auto_pilot_2 as wire
from scripts import wire_contract, wire_store
from tests import auto_pilot_2_vectors as v


def test_diamond_wire_replay():
    snapshot = wire_store.load(family="auto_pilot_2")
    for name, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        for instant, clock in enumerate(("0f009aa5355769", "0f069ff0ee576a")):
            ops, feedback, _ = wire_contract.timeline(case, snapshot["chars"], instant)
            assert [op.characteristic for op in ops[:4]] == [
                wire.CLOCK,
                wire.BLE,
                wire.PIC,
                wire.STATUS,
            ]
            assert any(row[3] == wire.STATUS for row in feedback)
            writes = defaultdict(list)
            for op in ops:
                if isinstance(op.kind, bool):
                    assert op.kind is True
                    writes[op.command].append(op)
            assert (
                writes["connect"][0].payload.hex() == writes["sync_clock"][0].payload.hex() == clock
            )
            if name.endswith(":legacy"):
                assert writes["setup"][-1].payload == v.T010
                assert any(row[3] == wire.LEGACY for row in feedback)
            if "prepare" in writes:
                prepare, sample, stop = writes["prepare"]
                assert sample.at_ms - prepare.at_ms == 22007
                assert stop.at_ms - sample.at_ms == 5007 and stop.payload == v.T015
                assert any(row[3] == wire.CALIBRATION for row in feedback)
            if name.endswith(":single"):
                assert writes["save"][-1].payload == v.T035
                assert writes["lateral"][-1].payload == v.T068
                assert writes["finish"][-1].payload == v.T065
            if name.endswith(":double"):
                assert writes["lateral"][-1].payload == v.T067
            if name.endswith(":old"):
                assert writes["lateral"][-1].payload == v.T052
            if name.endswith(":timed"):
                assert writes["switch:auto_pilot_2_massage=off"][0].payload == v.T080
