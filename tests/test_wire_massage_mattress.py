"""Both clock captures listen for reports without issuing a single bed command."""

import pytest

from scripts import wire_contract, wire_store
from tests import massage_mattress_vectors as v


@pytest.mark.parametrize("instant", (0, 1))
def test_passive_session(instant):
    snapshot = wire_store.load(family="massage_mattress")
    case = snapshot["scenarios"]["massage_mattress"]
    wire_store.require_full(case)
    session = wire_contract.timeline(case, snapshot["chars"], instant)
    (operation,) = session.operations
    assert operation.kind == "notify"
    assert operation.characteristic == "0000ffe1-0000-1000-8000-00805f9b34fb"
    assert [row[4] for row in session.device] == [
        v.VERSION, v.ACTIVE, v.TWIST, v.IGNORED, v.OFF, v.IDLE, v.HISTORY
    ]
    assert [value for *_, key, value in session.published if key == "massage_mattress_time"] == [
        601, 0
    ]
    assert [value for *_, key, value in session.published if key == "massage_mattress_program"] == [
        "Full body", "Twist", "Off", "Off"
    ]
