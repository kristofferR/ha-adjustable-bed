"""Aireloom Adapt / React 2.4.5. Width and sleeper arrangement select one layout."""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from typing import Final

from ..codec import aireloom_adapt as wire
from ..execution import ExecutionCapabilities

PREFIX = "694d6174-7444-4553-4341-"
SETTLE_SECONDS = 1
CHANNEL_SECONDS = 1.5
CONFIG_REFRESH_SECONDS = 0.5
TEST_HIGH_SETUP_SECONDS = 1.5
TEST_RESUME_SECONDS = 0.5
TEST_WRITE_SECONDS = 0.2
RESPONSE_SECONDS = {wire.SERIAL: 15, wire.CLOCK: 10, wire.PROFILE: 750, wire.HISTORY: 600}
ERASE_SECONDS = 10
SUMMARY_SECONDS = 5
COUNTDOWN = 600
QUALITY_RETRIES = 3
ATTEMPTS = 5
DELAYS = ((-10, -6), (-6, -3))
PRESSURES = (10, 30, 70, 127)
BINS = (0, 22, 40, 80)
MINIMUM = (0, 5, 15, 50, 120)
SOURCES = ("manual", "physical", "virtual", "saved", "edit")


@dataclass(frozen=True, slots=True)
class Layout:
    key: str
    title: str
    sides: tuple[str, ...]
    zones: range
    execution: ExecutionCapabilities = ExecutionCapabilities()

    @property
    def mode(self) -> int:
        return 0xBF if self.key == "1" else 0xAF

    @property
    def test_count(self) -> int:
        return 6 if self.key == "5" else 12

    def stop(self, side: str) -> bytes:
        return wire.STOPS["both" if self.key == "5" else side]

    def active(self, sample: wire.Status) -> int:
        left, right = sample.states
        if self.key in ("1", "5"):
            return int(bool(left))
        return int(bool(left)) + 2 * bool(right)

    def correction(self, targets: tuple[wire.Value, ...], sample: wire.Status) -> tuple[int, ...]:
        values = [0] * 12
        for i in self.zones:
            level = bisect_right(BINS, targets[i].value)
            if sample.pressures[i] < MINIMUM[level]:
                values[i] = PRESSURES[level - 1]
        return tuple(values)

    def test_values(self, high: bool, measured: tuple[int, ...] | None = None) -> tuple[int, ...]:
        return tuple(
            (127 if high else 10)
            if i < self.test_count and (measured is None or not 5 <= measured[i] <= 14)
            else 0
            for i in range(12)
        )


LAYOUTS: Final = {
    "1": Layout("1", "F1 · One sleeper across both sides", ("both",), range(12)),
    "2": Layout("2", "F2 · Left side", ("left",), range(6)),
    "3": Layout("3", "F3 · Right side", ("right",), range(6, 12)),
    "4": Layout("4", "F4 · Two independent sides", ("left", "right", "both"), range(12)),
    "5": Layout("5", "Single · 90 or 120 cm", ("left",), range(6)),
}


def eligible(version: str) -> bool:
    digits = version.replace(".", "")
    return digits.isdecimal() and not 2010 <= int(digits) < 6300


def levels(source: str, digits: str, side: str) -> tuple[int, ...]:
    """Select the six independent values from the app's expanded zone display."""
    manual = source == "manual"
    if len(digits) not in (8, 12) or any(
        x not in ("123456" if manual else "012345") for x in digits
    ):
        raise ValueError
    indices = (1, 3, 4, 5, 6, 7) if source in ("physical", "virtual") else (0, 2, 4, 5, 6, 7)
    six = tuple(
        (*DELAYS[int(i >= 2)], *PRESSURES)[int(digits[index]) - int(manual)]
        for i, index in enumerate(indices)
    )
    return ((0,) * 6 if side == "right" else six) + ((0,) * 6 if side == "left" else six)


def metrics(
    source: str, imperial: bool, weight: float | None, height: float | None, inches: int | None
) -> tuple[float, float] | None:
    if weight is None or height is None or not (math.isfinite(weight) and math.isfinite(height)):
        return None
    if imperial and source in ("physical", "virtual"):
        weight = int(int(weight) * 0.45359237)
        height = int((int(height) * 12 + (inches or 0)) * 2.54)
    if imperial and source == "manual" and inches is None:
        return None
    # Fresh manual sends lb and whole feet. Stored fields never convert again.
    return (weight, height) if weight > 0 and height > 0 else None


def grade(index: int, measured: int, target: int) -> int:
    if measured > 6:
        return 2 + bisect_right(BINS, measured)
    first, second = DELAYS[int(index % 6 >= 2)]
    return 2 if target != first and (target == second or measured >= 2) else 1


def display(
    layout: Layout, sample: wire.Status, targets: tuple[wire.Value, ...]
) -> dict[str, object]:
    indices = range(6) if layout.key == "1" else layout.zones
    # The app displays the first two chambers of each side twice.
    expanded = [i for i in indices for _ in range(2 if i % 6 < 2 else 1)]
    result: dict[str, object] = {}
    for flag, raw in (("occupied", sample.occupied), ("movement", sample.movement)):
        mask = raw | (raw >> 6) if layout.key == "1" else raw
        result[flag] = [bool(mask & (1 << i)) for i in expanded]
    values = [sample.pressures[i] for i in expanded]
    if layout.key == "1" and sample.presence[1]:
        values = [sample.pressures[i + 6] + sample.pressures[i] // 2 for i in expanded]
    result["pressures_mb"] = values
    if targets:
        result["levels"] = [
            grade(i, value, targets[i].value) for i, value in zip(expanded, values, strict=True)
        ]
    return result


def profile_frame(mode: int, values: tuple[int, ...]) -> bytes:
    if not all(-10 <= value <= 127 for value in values):
        raise ValueError
    return wire.profile(mode, values)


def clock_frame(epoch: int) -> bytes:
    return wire.clock(0x0F, epoch)
