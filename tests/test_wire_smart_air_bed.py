"""Exercise every Smart Air Bed layout at both replay instants."""

import pytest

from scripts import wire_contract, wire_store
from tests.smart_air_bed_vectors import TX


@pytest.mark.parametrize("instant", (0, 1))
def test_pump_lifecycle_and_motion(instant):
    snapshot = wire_store.load(family="smart_air_bed")
    frames = set()
    assert len(snapshot["scenarios"]) == 6
    for case in snapshot["scenarios"].values():
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        writes = [op for op in run.operations if op.kind is False]
        frames.update(op.payload for op in writes)
        assert [op.payload for op in writes[:2]] == [b"R>DPRC\n", b"R>SP\n"]
        for command, offsets in (
            ("lease:expire", [0, 500, 1000, 1500, 1700]),
            ("lease:stop", [0, 500, 1000, 1375]),
        ):
            held = [op for op in writes if op.command == command]
            assert held[0].payload.startswith(b"C>EXCAPE>")
            assert [op.at_ms - held[0].at_ms for op in held] == offsets
            assert [op.payload for op in held[1:]] == [b"R>SP\n"] * (len(held) - 2) + [b"C>STOPN\n"]
            samples = [
                value
                for at, _, _, key, value in run.published
                if held[0].at_ms < at < held[-1].at_ms and key == "smart_air_pressure"
            ]
            assert len(samples) >= 2 and samples[0] > samples[-1]
    assert {frame for _, _, frame in TX} <= frames
