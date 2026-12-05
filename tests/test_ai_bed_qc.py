"""Production-line diagnostics use the traced phases and receiver feedback."""

import asyncio

import pytest

from custom_components.adjustable_bed.beds.ai_bed.controller import pause
from custom_components.adjustable_bed.beds.ai_bed.qc import ITEMS, PhaseResult, Runner, _verdict
from tests.hold_lease_wire import virtual_clock


@pytest.mark.parametrize(("duty", "result"), [(7, "fail"), (8, "pass"), (92, "pass"), (93, "fail")])
async def test_vibration_accepts_only_the_traced_active_duty_range(duty, result):
    writes = []
    running = False

    async def send(packet, _cancel, on_attempt):
        nonlocal running
        if on_attempt:
            on_attempt()
            writes.append(packet.hex())
        if packet[2] == 0x47:
            runner.load.receive({"caps": 4})
        elif packet[2] == 0x46:
            runner.sample.receive({"espDet": 0, "footDuty": duty if running else 0})
        elif packet[2] == 0x16:
            running = packet[3] == 1
        return True

    runner = Runner(send, pause, asyncio.Event(), asyncio.Event())
    with virtual_clock():
        verdicts = await runner.run(("head_vibration",))
    assert verdicts["head_vibration"]["result"] == result
    assert writes == ["aa06160100bb", "aa06160200b8"]


@pytest.mark.parametrize(("return_height", "result"), [(0, "pass"), (250, "fail")])
async def test_selected_lifts_share_a_batch_and_require_return_travel(return_height, result):
    writes = []
    names = ("headHeight", "footHeight")
    heights = dict.fromkeys(names, 200)
    ramps = {name: [] for name in names}
    stages = dict.fromkeys(names, 0)

    async def send(packet, _cancel, on_attempt):
        if on_attempt:
            on_attempt()
            writes.append(packet.hex())
        if packet[2] == 0x0C:
            axis = 0 if packet[3] != 255 else 1
            name = names[axis]
            stages[name] += 1
            if stages[name] == 1:
                ramps[name] = [200, 100, 0]
            elif stages[name] == 2:
                ramps[name] = list(range(0, 1001, 50))
            else:
                ramps[name] = list(range(1000, return_height - 1, -50))
        elif packet[2] == 0x46:
            port = sum(
                1 << (axis * 2 + (stages[name] != 2))
                for axis, name in enumerate(names)
                if ramps[name]
            )
            runner.sample.receive({"port0": port})
        elif packet[2] == 0x47:
            for name in names:
                if ramps[name]:
                    heights[name] = ramps[name].pop(0)
            runner.load.receive({**heights, "headMax": 1000, "footMax": 1000})
        return True

    runner = Runner(send, pause, asyncio.Event(), asyncio.Event())
    with virtual_clock():
        verdicts = await runner.run(("head_lift", "foot_lift"))
    assert set(writes[:2]) == {"aa080c00ffffff51", "aa080cffff00ff51"}
    assert set(writes[2:4]) == {"aa080c14ffffff45", "aa080cffff14ff45"}
    assert set(writes[4:]) == set(writes[:2])
    assert {verdict["result"] for verdict in verdicts.values()} == {result}, verdicts
    if result == "fail":
        assert all(verdict["reason"] == "strokeIncomplete" for verdict in verdicts.values())


@pytest.mark.parametrize(
    ("baseline", "peak", "other_peak", "reason"),
    [
        (200, 300, 0, "none"),
        (50, 200, 0, "none"),
        (50, 199, 0, "pressureTooLow"),
        (50, 199, 300, "crossWired"),
    ],
)
def test_waist_verdict_checks_absolute_and_relative_pressure_and_opposite_probe(
    baseline,
    peak,
    other_peak,
    reason,
):
    verdict = _verdict(
        ITEMS["left_waist"],
        {"leftPressureAdc": baseline, "rightPressureAdc": 0},
        [
            PhaseResult(
                drive=True, signal_read=True, loads=[baseline, peak], opposite=[0, other_peak]
            ),
            PhaseResult(drive=True, signal_read=True, loads=[peak, baseline]),
        ],
    )
    assert verdict["result"] == ("pass" if reason == "none" else "fail")
    assert verdict["reason"] == reason
