"""Every direct MED path sees exactly one tap and no release at either instant."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.smart_mattress_pro import NOTIFY, WRITE
from tests.smart_mattress_pro_vectors import BUTTONS, CELLS, SETTINGS


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    "route", ("smart_mattress_pro", "smart_mattress_pro:7", "smart_mattress_pro:other")
)
def test_mattress_sessions(route, instant):
    snapshot = wire_store.load(family="smart_mattress_pro")
    entry = snapshot["scenarios"][route]
    wire_store.require_full(entry)
    trace = wire_contract.timeline(entry, snapshot["chars"], instant)
    writes = defaultdict(list)
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == NOTIFY and op.command == "connect"
            continue
        assert op.characteristic == WRITE and op.kind is (route != "smart_mattress_pro:7")
        writes[op.command].append(op.payload.hex())
    expected = {f"button:smart_mattress_{key}": [raw] for key, raw in BUTTONS}
    for key, option, raw in SETTINGS:
        domain = "switch" if key == "turning" else "select"
        expected[f"{domain}:smart_mattress_{key}={option}"] = [raw]
    for _, direction, strength, raw in CELLS:
        expected.setdefault(f"cells:{direction}:{strength}", [raw])
    for termination in ("expire", "stop"):
        expected[f"lease:{termination}"] = ["234635260d0a"]
    assert writes == expected
    assert len(entry["info"]["interrupted_writes"]) == 1
    assert all(row[2:4] == ["notify", NOTIFY] for row in trace.device)
    values = defaultdict(list)
    for _, _, _, key, value in trace.published:
        values[key].append(value)
    assert values["smart_mattress_mode"] == ["Off", "Automatic", "Pressure relief"]
    assert values["smart_mattress_posture"] == ["On back"]
    assert values["smart_mattress_history"] == ["2024-12-31 01:02:03"]
    assert len(values["pressure_history"][0]) == 4
    assert values["support_cells"][-1] == {"waist": [17, 18], "thigh": [23, 24]}
    assert [v[:2] for v in values["cell_pressures"]][:3] == [[1, 17], [1.1, 17], [1.1, 17.1]]
    assert values["cell_pressures"][-1][-1] == 32.9
