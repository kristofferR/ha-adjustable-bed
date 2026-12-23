"""Pin the topper's session in both directions, at both clocks, and its interrupted steps."""

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.ghostbed_topper import NOTIFY, WRITE
from tests import ghostbed_topper_vectors as v
from tests.ghostbed_topper_vectors import KEYS, Key


@pytest.mark.parametrize("instant", (0, 1))
def test_session(instant):
    snapshot = wire_store.load(family="ghostbed_topper")
    assert set(snapshot["scenarios"]) == {"ghostbed_topper"}
    case = snapshot["scenarios"]["ghostbed_topper"]
    wire_store.require_full(case)
    session = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[str]] = {}
    times: dict[str, list[int]] = {}
    for op in session.operations:
        if op.kind == "notify":
            assert op.characteristic == NOTIFY
            continue
        assert op.characteristic == WRITE and op.kind is False
        writes.setdefault(op.command, []).append(op.payload.hex())
        times.setdefault(op.command, []).append(op.at_ms)
    clock = ("51980001000407ea070102030405", "51980001000407ea07070f142238")[instant]
    assert writes["connect"] == writes["sync_clock"] == [clock]
    assert writes["stop_all"] == writes["off"] == [KEYS[Key.OFF]]
    assert all(b - a >= 200 for at in times.values() for a, b in zip(at, at[1:], strict=False))
    # Nothing heats but the presses and the start that ask for it.
    heating = {name for name, sent in writes.items() if KEYS[Key.HEATING] in sent}
    assert heating == {"heating:on", "heating:off"}
    started = {name: sent for name, sent in writes.items() if any(f[10:12] == "05" for f in sent)}
    assert started == {"start": [v.START], "start:cool": ["5198000100050700000701060001"]}
    if instant:
        return
    # A finished lease ends the steps. STOP ends them and turns the topper off.
    assert writes["lease:expire"][-1] == KEYS[Key.VIBRATION]
    assert writes["lease:stop"][-2:] == [KEYS[Key.VIBRATION], KEYS[Key.OFF]]
    warm = [value for *_, key, value in session.published if key == "ghostbed_topper_temperature"]
    assert len(set(warm) - {None}) > 1
