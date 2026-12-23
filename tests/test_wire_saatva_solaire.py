"""Exercise both layouts, write modes, pump models and poll transitions at each instant."""

import pytest

from scripts import wire_contract, wire_store
from tests.saatva_solaire_vectors import TX


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("dual", [False, True])
def test_solaire_session(instant, dual):
    snapshot = wire_store.load(family="saatva_solaire")
    case = snapshot["scenarios"]["saatva_solaire:dual" if dual else "saatva_solaire"]
    wire_store.require_full(case, snapshot)
    run = wire_contract.timeline(case, snapshot["chars"], instant)
    subscribe, *writes = run.operations
    assert subscribe.kind == "notify"
    assert subscribe.characteristic == "0000ffe1-0000-1000-8000-00805f9b34fb"
    assert all(op.kind is dual and op.characteristic == subscribe.characteristic for op in writes)
    sent = {}
    for op in writes:
        sent.setdefault(op.command, []).append(op.payload)
    expected = {
        "async_refresh_diagnostics": [TX["pressure"]],
        "button:solaire_refresh_pressure": [TX["pressure"]],
        "button:solaire_refresh_settings": [TX["settings"]],
        "switch:solaire_auto_fill=on": [TX["on"]],
        "switch:solaire_auto_fill=off": [TX["off"]],
        "auto_fill:readback": [TX["on"], TX[f"recall_2_{int(dual)}"], TX["settings"], TX["pressure"]],
        "pressure:readback": [TX[f"increase_{int(dual)}"], TX["pressure"]],
        "memory:readback": [TX[f"recall_2_{int(dual)}"], TX["pressure"]],
        "lease:expire": [TX[f"increase_{int(dual)}"]],
        "lease:stop": [TX[f"increase_{int(dual)}"]],
    }
    for side, channel in (("side_1", 1), ("side_2", 0)) if dual else (("single", 0),):
        for action in ("increase", "decrease", "save_1", "save_2", "recall_1", "recall_2"):
            expected[f"button:solaire_{action}_{side}"] = [TX[f"{action}_{channel}"]]
        if dual:
            expected[f"button:solaire_check_{side}"] = [TX[f"check_{channel}"]]
    assert sent == expected

    state = {key: value for _, _, kind, key, value in run.published if kind == "state"}
    side = "side_1" if dual else "single"
    assert state["solaire_auto_fill"] is True
    assert state[f"solaire_{side}_pressure"] == state[f"solaire_{side}_memory_2"] == (48 if dual else 36)


@pytest.mark.parametrize("instant", [0, 1])
def test_a_2618bd_pump_reads_pressure_through_the_settings_query(instant):
    snapshot = wire_store.load(family="saatva_solaire")
    case = snapshot["scenarios"]["saatva_solaire:2618bd"]
    wire_store.require_full(case, snapshot)
    run = wire_contract.timeline(case, snapshot["chars"], instant)
    queries = [op.payload for op in run.operations if op.payload in (TX["pressure"], TX["settings"])]
    assert queries[0] == TX["pressure"]
    assert queries.count(TX["settings"]) > 1
    state = {key: value for _, _, kind, key, value in run.published if kind == "state"}
    assert state["solaire_side_1_memory_1"] == 12
    assert state["solaire_side_1_memory_2"] is None
