"""Literal Sleep Spa callback vectors, expanded from the Full wire recording."""

from __future__ import annotations

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store


@pytest.mark.parametrize(
    ("suffix", "base", "model", "dialect", "cycle", "query"),
    [
        ("255", "s5000", 1, "bitmap", ["05020004000000"] * 2 + ["05020000000000"], "00b0"),
        ("255", "s9000", 1, "star", ["5a0103103070a5"] * 2 + ["5a010310300fa5"], "5ab000a5"),
        ("256", "s5000", 1, "star", ["5a0103103070a5"] * 2 + ["5a010310300fa5"], "5ab000a5"),
        ("256", "s9000", 1, "bitmap", ["05020004000000"] * 2 + ["05020000000000"], "00b0"),
        ("257", "s5000", 1, "star", ["5a0103103070a5", "5a010310300fa5"], "5ab000a5"),
        ("257", "s9000", 2, "bitmap", ["5a0103103070a5", "5a010310300fa5"], "5ab000a5"),
        ("257", "s9000", 3, "star", ["5a0103103070a5", "5a010310300fa5"], "5ab000a5"),
    ],
)
def test_current_receiver_write_vectors(suffix, base, model, dialect, cycle, query):
    snapshot = wire_store.load(family="sleep_spa")
    key = f"sleep_spa:{suffix}:{base}:{model}:{dialect}"
    case = snapshot["scenarios"]["sleep_spa" if key == "sleep_spa:255:s5000:1:bitmap" else key]
    wire_store.require_full(case, snapshot)
    runs = [wire_contract.timeline(case, snapshot["chars"], instant) for instant in (0, 1)]

    for run in runs:
        writes = defaultdict(list)
        for op in run.operations:
            if op.payload:
                assert op.kind is False
                writes[op.command].append(op.payload.hex())
        assert writes["button:sleep_spa_cycle"] == cycle
        assert writes["button:sleep_spa_refresh_light"] == [query]

        if suffix == "257":
            save, stop = (
                ("5a0103103092a5", "5a010310300fa5")
                if dialect == "star"
                else ("05020800400000", "05020000000000")
            )
            assert writes["button:sleep_spa_save_tv"] == [save] * 110 + [stop]
            assert len(writes["sync_clock"]) == 1
        if suffix == "257" and base == "s9000":
            assert writes["button:sleep_spa_refresh_sonic"] == ["5ab000a5", "5ae000a5", "5ae000a5"]
            assert writes["button:sleep_spa_bluetooth"] == ["5ae000a5", "5a0103104031a5"]
            assert writes["button:sleep_spa_usb"] == [
                "5a0103105003a5",
                "5a010310300fa5",
                "5ab000a5",
                "5ae000a5",
            ]

    if suffix == "257":
        clocks = [
            next(op.payload for op in run.operations if op.command == "sync_clock") for run in runs
        ]
        assert clocks[0] != clocks[1]
        assert all(clock.startswith(b"\x5a\x14\x07") and clock[-1] == 0xA5 for clock in clocks)
