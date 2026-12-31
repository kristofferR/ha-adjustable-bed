"""Replay the app-specific stop, delivery and subscription paths at both instants."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store
from tests.test_yzm_direct import E_NOTIFY, E_STOP, E_WRITE, NOTIFY, O_NOTIFY, O_WRITE, STOP, WRITE


@pytest.mark.parametrize("instant", (0, 1))
def test_direct_receiver_sessions(instant):
    snapshot = wire_store.load(family="yzm_p1")
    for route, case in snapshot["scenarios"].items():
        if not route.startswith(("yunzhimian", "ldfy")):
            continue
        wire_store.require_full(case)
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        indexed = ":ecbed" in route
        okin = ":okin" in route
        tx, rx = (E_WRITE, E_NOTIFY) if indexed else (O_WRITE, O_NOTIFY) if okin else (WRITE, NOTIFY)
        writes = defaultdict(list)
        assert trace.operations[0].kind == "notify" and trace.operations[0].characteristic == rx
        for op in trace.operations[1:]:
            assert op.characteristic == tx and op.kind is True
            writes[op.command].append(op)
        if indexed or okin:
            assert all(row[1] == 0 and row[3].startswith("yzm_lift_") for row in trace.published)
            change = writes["number:yzm_lift_0=20"][-1]
            assert any(row[0] > change.at_ms and row[3:] == ["yzm_lift_0", 20] for row in trace.published)
        if indexed:
            stop, foot = writes["number:yzm_lift_1=0"]
            assert any(
                stop.at_ms < row[0] < foot.at_ms and row[3:] == ["yzm_lift_0", None]
                for row in trace.published
            )
            index = 1
            for action, group in writes.items():
                for op in group:
                    assert op.payload[0] == index
                    index += 1
                assert group[0].payload[1:].hex() == E_STOP
                if action.startswith("lease:") or action == "stop_all":
                    assert all(op.payload[1:].hex() == E_STOP for op in group)
                else:
                    assert len(group) == 2 and group[1].at_ms - group[0].at_ms >= 100
            assert len(writes["lease:stop"]) == 2
            continue
        if route.startswith("ldfy"):
            assert writes["stop_all"][0].payload.hex().upper() == STOP
            assert writes["lease:stop"][-1].payload.hex().upper() == STOP
            if okin:
                assert writes["memory:after_stop"][0].payload == writes["memory_recall_1"][0].payload
                assert writes["snore:both"][0].payload.hex() == "0b0a1e030800b4030800b4"
            else:
                assert writes["schedule:wake"][0].payload.hex() == "aa08d1061e410700"
                assert any(row[3:] == ["yzm_wake_level", 7] for row in trace.published)
        else:
            assert "stop_all" not in writes
            assert len(writes["lease:stop"]) == 1
            assert writes["schedule:left"][0].payload.hex() == "0b0a581605060fffffffff"
            assert writes["snore:split"][0].payload.hex() == "0b0a1e030800b407080e10"
            assert any(row[3:] == ["yzm_air_fill_schedule", "22:30 (Mon, Wed, Sun)"] for row in trace.published)
