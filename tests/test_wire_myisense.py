"""Both frozen instants exercise the selected myisense controller, roles and timing."""

import pytest

from scripts import wire_contract, wire_store
from tests.keeson_vectors import MYISENSE_FRAMES
from tests.myisense_vectors import PRESSURES, STOPS


@pytest.mark.parametrize("instant", (0, 1))
def test_myisense_full_wire(instant):
    data = wire_store.load(family="myisense")
    for name, case in data["scenarios"].items():
        wire_store.require_full(case)
        timeline = wire_contract.timeline(case, data["chars"], instant)
        assert timeline.device and timeline.published
        writes = [op for op in timeline.operations if op.kind is None or type(op.kind) is bool]
        assert all(op.kind is True for op in writes)
        assert not any(op.command == "connect" for op in writes)
        if name == "myisense_pump":
            assert not any(op.kind == "notify" for op in timeline.operations)
            assert [
                (op.characteristic, op.payload.hex())
                for op in writes
                if op.command in ("stop_all", "disconnect")
            ] == [(uuid, value) for uuid, _, value in STOPS]
            for side, uuid, pressure, value in PRESSURES:
                control = (
                    f"{side}:55"
                    if pressure == 55
                    else f"number:myisense_{side}_firmness={pressure}"
                )
                assert [
                    (op.characteristic, op.payload.hex()) for op in writes if op.command == control
                ] == [(uuid, value)]
            continue
        assert {op.payload.hex() for op in writes} == set(MYISENSE_FRAMES)
        assert {op.characteristic for op in writes} == {"0000ffe9-0000-1000-8000-00805f9b34fb"}
        hold = [op for op in writes if op.command == "lease:stop"]
        assert len(hold) == 10 and all(op.payload.hex() == MYISENSE_FRAMES[1] for op in hold)
        assert [op.at_ms - hold[0].at_ms for op in hold] == list(range(0, 1375, 150))
        assert [op.payload.hex() for op in writes if op.command == "preset_anti_snore"][-2:] == [
            MYISENSE_FRAMES[8],
            MYISENSE_FRAMES[6],
        ]
        assert {op.payload.hex() for op in writes if op.command == "button:myisense_snoring"} == {
            MYISENSE_FRAMES[15],  # Refresh the counts after the two startup waits.
            MYISENSE_FRAMES[0],
            MYISENSE_FRAMES[3],
        }
