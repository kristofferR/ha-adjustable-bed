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

    for instant, run in enumerate(runs):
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
            assert writes["button:sleep_spa_save_tv"] == [save] * 55 + [stop]
            assert len(writes["sync_clock"]) == 1
            assert writes["alarm:enable"][1] == (
                "5a14074a010205030405a5", "5a14074a071004021338a5",
            )[instant]
            assert writes["alarm:enable"][2] == (
                "5a150bff63636363630107000001a5"
                if base == "s5000" else "5a160bff63636363000107000001a5"
            )
            assert writes["alarm:enable"][0] == writes["alarm:enable"][-1] == "5ac000a5"
            assert len(writes["alarm:disable"]) == 3
            if base == "s9000":
                assert writes["button:sleep_spa_refresh_sonic"] == ["5ab000a5", "5ae000a5", "5ae000a5"]
                assert writes["button:sleep_spa_bluetooth"] == ["5ae000a5", "5a0103104031a5"]
                assert writes["button:sleep_spa_usb"] == [
                    "5a0103105003a5",
                    "5a010310300fa5",
                    "5ab000a5",
                    "5ae000a5",
                ]
                assert writes["hold:volume"] == ["5a0103104016a5"] * 5 + [stop]

    if suffix == "257":
        clocks = [
            next(op.payload for op in run.operations if op.command == "sync_clock") for run in runs
        ]
        assert clocks[0] != clocks[1]
        assert all(clock.startswith(b"\x5a\x14\x07") and clock[-1] == 0xA5 for clock in clocks)


@pytest.mark.parametrize(
    ("scenario", "clock_prefix", "alarm", "alarm_query"),
    [
        ("4202-old", "07", "0705ff0507000001a5", "00c0"),
        ("4202-advanced", "5a1407", "5a160bff63636363000107000001a5", "5ac000a5"),
        ("4202-ai", "5a1407", "5a150bff63636363000107000001a5", "5ac000a5"),
    ],
)
def test_cb254202_alarm_family_at_both_clocks(scenario, clock_prefix, alarm, alarm_query):
    snapshot = wire_store.load(family="sleep_spa")
    case = snapshot["scenarios"][f"sleep_spa:{scenario}"]
    wire_store.require_full(case, snapshot)
    clocks = []
    for instant in (0, 1):
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        writes = [op.payload.hex() for op in run.operations if op.payload and op.command == "alarm:enable"]
        preflight, clock, write, query = writes
        assert preflight == alarm_query
        assert (write, query) == (alarm, alarm_query)
        assert clock.startswith(clock_prefix)
        clocks.append(clock)
    assert clocks[0] != clocks[1]


def test_cb37_paged_startup_and_single_retry_at_both_clocks():
    snapshot = wire_store.load(family="sleep_spa")
    case = snapshot["scenarios"]["sleep_spa:cb37"]
    wire_store.require_full(case, snapshot)
    first = "2a000005810901ffff00002225124b"
    other_pages = ["2a000005810902ffff00002225124b", "2a000005810980ffff00002225124b"]
    for instant, clock in enumerate(("aa00000301081a01020503040500", "aa00000301081a07100402133805")):
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        startup = [op.payload.hex() for op in run.operations if op.payload and op.command == "connect"]
        config = [
            op.payload.hex() for op in run.operations
            if op.command == "background" and op.payload.startswith(bytes.fromhex("2a00000581"))
        ]
        assert startup == [first, clock, "2a0000058200"]
        assert config == [*other_pages, first, *other_pages]
