"""Two-way mattress replay at both clock instants for all five layouts."""

from collections import defaultdict

import pytest

from custom_components.adjustable_bed.codec import aireloom_adapt as wire
from scripts import wire_contract, wire_store
from tests import aireloom_adapt_vectors as vectors


@pytest.mark.parametrize(
    ("suffix", "key"), (("", "1"), (":F2", "2"), (":F3", "3"), (":F4", "4"), (":single", "5"))
)
def test_mattress_replay(suffix, key):
    snapshot = wire_store.load(family="aireloom_adapt")
    case = snapshot["scenarios"]["aireloom_adapt" + suffix]
    wire_store.require_full(case)
    clocks = []
    for instant in (0, 1):
        ops, feedback, published = wire_contract.timeline(case, snapshot["chars"], instant)
        writes = defaultdict(list)
        subscribed = set()
        for op in ops:
            if op.kind == "notify":
                subscribed.add(op.characteristic)
            elif isinstance(op.kind, bool):
                assert op.characteristic in subscribed
                assert op.kind == (op.characteristic != wire.PROFILE)
                writes[op.command].append(op)
        assert not writes["connect"]
        assert writes["sync_clock"][0].at_ms == 1000
        clocks.append(writes["sync_clock"][0].payload)
        assert writes["info"][0].payload.hex() == vectors.CONFIG
        clock, adjustment, history = writes["summary:correct"]
        assert adjustment.at_ms - clock.at_ms == 5007
        assert adjustment.payload.hex() == vectors.CORRECTIONS[key]
        assert history.characteristic == wire.HISTORY and history.payload.hex() == "ff00"
        assert writes["summary:archive"][-1].payload.hex() == vectors.ERASE
        high, low = writes["aireloom:quality"]
        assert low.at_ms - high.at_ms == 600207
        assert high.payload.hex() == (vectors.HIGH_SINGLE if key == "5" else vectors.HIGH)
        assert low.payload.hex() == (vectors.LOW_SINGLE if key == "5" else vectors.LOW)
        assert any(row[3] == wire.STATUS for row in feedback)
        assert any(
            row[3].startswith("aireloom_adapt_pressure_") and row[4] == 140 for row in published
        )
    assert clocks[0] != clocks[1]
