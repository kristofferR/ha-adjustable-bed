"""Independent checks on both directions of Air-Pedic replay."""

import pytest

from scripts import wire_contract, wire_store


@pytest.mark.parametrize("instant", [0, 1])
def test_two_port_pump_selects_the_advertised_write_mode(instant):
    snapshot = wire_store.load(family="air_pedic")

    def writes(sid, response):
        case = snapshot["scenarios"][sid]
        wire_store.require_full(case)
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        frames = [op for op in trace.operations if isinstance(op.kind, bool)]
        assert frames and all(op.kind is response for op in frames)
        return [(op.command, op.at_ms, op.characteristic, op.payload) for op in frames]

    assert writes("air_pedic", False) == writes("air_pedic:anm2", True)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("variant", ["anm2", "anm4", "ras", "reverie", "rev", "rev_lumbar"])
def test_air_pedic_replay(instant, variant):
    snapshot = wire_store.load(family="air_pedic")
    case = snapshot["scenarios"][f"air_pedic:{variant}"]
    wire_store.require_full(case)
    commands = dict(
        wire_contract.ordered(
            case["commands"], case["info"]["second"]["commands"] if instant else {}
        )
    )
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)

    def actions(name):
        return [
            (op.at_ms - commands[name]["at_ms"], op.payload.hex())
            for op in timeline.operations
            if op.command == name
        ]

    if variant in ("anm2", "anm4", "ras"):
        stop, query = {
            "anm2": ("55020400000000025daa", "5502830000000002dcaa"),
            "anm4": ("55040400000000025faa", "5504830000000002deaa"),
            "ras": ("01", ""),
        }[variant]
        assert actions("right:stop") == [
            (0, stop),
            (300, stop),
            (600, stop),
            (900, stop),
            (1000, query),
        ]
        assert actions("right:refresh")[-1][1] == query
        published = {(row[3], row[4]) for row in timeline.published if row[2] == "state"}
        assert ("air_pedic_left_middle", 33) in published
        assert ("air_pedic_right_middle", 22) in published
        assert (("air_pedic_left_ends", 42) in published) == (variant != "anm2")
        return

    up, down, release = (
        ("550154", "550356", "55ffaa") if variant == "reverie" else ("01", "02", "00")
    )
    assert actions("hold_head_up") == [(0, up), (1100, release)]
    assert actions("lease:stop")[:2] == [(0, up), (1475, release)]
    assert actions("button:air_pedic_test") == [(0, up), (4007, down), (4114, release)]
    assert actions("button:air_pedic_wake") == [
        (2000, up),
        (2007, up),
        *((t, up) for t in range(2200, 10000, 200)),
        (12000, release),
        (12200, release),
        (12400, release),
    ]
