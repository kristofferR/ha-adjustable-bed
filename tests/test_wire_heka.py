"""End-to-end HEKA sequences, including timing, replies and lease interruption."""

import pytest

from scripts import wire_contract, wire_store
from tests.heka_vectors import VECTORS


@pytest.fixture(scope="module")
def cases():
    return wire_store.load(family="heka")


def vector(index):
    return VECTORS[index - 1][2]


def writes(case, name, instant=0):
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    assert commands[name]["status"] == "ok"
    return [
        (at, frame) for at, _, kind, frame, *_ in commands[name]["writes"] if isinstance(kind, bool)
    ]


@pytest.mark.parametrize("sid", ("heka", "heka:l5", "heka:l7"))
def test_every_base_program_and_interrupt(cases, sid):
    case = cases["scenarios"][sid]
    massage = sid != "heka"
    cursor = 257
    names = (
        "relax",
        "reading",
        "anti_snore",
        "yoga",
        "zero_gravity",
        "movie",
        "leisure",
        "rest",
        "game",
        "empty",
        "health",
        "assist",
        "comfort",
    )
    frequency = 2
    for name in names:
        run = writes(case, f"button:heka_{name}")
        assert run[0] == (0, vector(1))
        with_massage = name in ("relax", "leisure", "health")
        if massage:
            assert run[1][0] == 200
            assert bytes.fromhex(run[1][1])[9:13] == bytes((0, 0, frequency, 0xFF))
            if with_massage:
                frequency = 2 if name == "health" else 1
        offsets = [400, 600, 800, 1200 if name == "anti_snore" else 1000]
        if with_massage:
            offsets.append(1200)
        expected = [(at, vector(cursor + i)) for i, at in enumerate(offsets)]
        cursor += len(expected)
        if with_massage and not massage:
            expected.pop(0)
        assert run[1 + int(massage) :] == expected
    assert cursor == 312
    for name, at, index in (
        ("preset_flat", 800, 2),
        ("button:heka_sleep", 400, 3),
        ("memory_recall_1", 400, 5),
        ("memory_program_1", 0, 4),
    ):
        assert writes(case, name)[-1] == (at, vector(index))
    if massage:
        for timer, minutes in enumerate((10, 20, 30)):
            run = writes(case, f"massage_timer_{minutes}")
            assert [at for at, _ in run] == [0, 200, 400]
            assert [bytes.fromhex(frame)[12] for _, frame in run[1:]] == [timer, timer]
    for name, at in (("lease:stop", 650), ("lease:expire", 700)):
        run = writes(case, name)
        assert (500, vector(17)) in run
        assert [time for time, frame in run if frame == vector(1)] == [0, at]
    positions = {
        value
        for _, _, kind, key, value in case["info"]["published"]
        if kind == "position" and key == "back"
    }
    assert {15, 25, 30} <= positions


def test_report_route_both_instants_and_notification_ownership(cases):
    for sid, case in cases["scenarios"].items():
        if sid in ("heka", "heka:l5", "heka:l7"):
            continue
        clocks = []
        for instant in (0, 1):
            trace = wire_contract.timeline(case, cases["chars"], instant)
            assert any(
                event[2] == "notify" and event[4] == "eaea0602010203040c04"
                for event in trace.device
            )
            monitor = writes(case, "sleep:monitor", instant)
            clocks.append(monitor[0][1])
            assert [frame for _, frame in monitor[1:]] == ["eaea060107", "eaea060006"]
            assert [frame for _, frame in writes(case, "sleep:read_report", instant)] == [
                "eaea0101",
                "eaea0303",
                "eaea04000004",
            ]
            assert writes(case, "sleep:clear_report", instant)[-1][1] == "eaea0505"
        assert clocks[0] != clocks[1]


def test_shared_tabs_and_activation(cases):
    for sid in ("heka:am", "heka:as"):
        case = cases["scenarios"][sid]
        assert [f for _, f in writes(case, "connect") if f.startswith("8e5a4c")] == [
            vector(321),
            vector(320),
        ]
        for tab, on, off in (("heka_work", 325, 323), ("heka_other_work", 324, 322)):
            assert writes(case, f"switch:{tab}=on")[0][1] == vector(on)
            assert writes(case, f"switch:{tab}=off")[0][1] == vector(off)
        assert writes(case, "setup:resume") == [
            (200, vector(379)),
            (400, vector(324)),
            (600, vector(325)),
            (807, vector(321)),
            (1014, vector(320)),
        ]
    for sid in ("heka:al", "heka:ar_secondary", "heka:ac"):
        case = cases["scenarios"][sid]
        activation = writes(case, "setup:activate")
        expected = [
            347,
            344,
            346,
            *([336] if sid != "heka:ac" else []),
            330,
            315,
            324,
            320 if sid.endswith("secondary") else 321,
        ]
        assert [frame for _, frame in activation] == [vector(i) for i in expected]
        assert activation[0][0] == 200 and activation[3][0] == pytest.approx(30000, abs=1)
        setup = writes(case, "setup:calibrate")
        assert [frame for _, frame in setup[-5:]] == [vector(i) for i in (349, 350, 351, 352, 336)]
        assert setup[-1][0] == pytest.approx(30200, abs=1)
