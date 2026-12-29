"""Adaptiq Sleep models. Postures are independent of physical bed sides."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Final

from ..execution import ExecutionCapabilities

ADVERTISED_SERVICE: Final = "69a61cf1-4fa6-4734-83d1-b35e5a6d28c9"
ADVERTISED_SERVICE_V2: Final = "c6bb4c05-83aa-4e70-b8a1-164e0082e507"
V2_LABEL: Final = "Adaptiq Sleep (Swiss Sense four-zone mattress)"
MODES: Final = ("off", "breathing_2", "breathing_1", "relax", "gentle_sway")
DURATIONS: Final = (5, 10, 15)
INTENSITIES: Final = (0.0, 0.5, 1.0)
LEVELS: Final = tuple(i / 10 for i in range(11))
ZERO: Final = (0,) * 5
POSTURES: Final = {
    "back": ZERO,
    "belly": (0, 0, 3, 3, 0),
    "side": (0, -2, 2, -2, 0),
    "undefined": ZERO,
}
BODIES: Final = {
    "oval": (1, 1, 1.5, 1.5, 0),
    "a_type": (0, 3, 3, 3, 0),
    "hourglass": (0, -1, 3, 2, 0),
    "square": (1, 1, 1, 1, 0),
    "v_type": (0, -2, -1, 0, 0),
    "undefined": ZERO,
}


@dataclass(frozen=True, slots=True)
class AdaptiqProfile:
    key: str = "adaptiq"
    visible_zones: int = 5
    interval_ms: int = 100
    execution: ExecutionCapabilities = ExecutionCapabilities()


ADAPTIQ: Final = AdaptiqProfile()
ADAPTIQ_V2: Final = replace(ADAPTIQ, key="adaptiq_v2", visible_zones=4)
PROFILES: Final = {ADAPTIQ.key: ADAPTIQ, ADAPTIQ_V2.key: ADAPTIQ_V2}


def snap(value: float, stops: tuple[float, ...]) -> float:
    if not 0 <= value <= 1:
        raise ValueError("Invalid slider value")
    return min(stops, key=lambda stop: abs(stop - value))


def base_levels(body: str, weight_kg: int) -> tuple[int, ...]:
    """Posture offsets are integers, so rounding commutes with adding them."""
    adjustment = 0.0
    if 0 <= weight_kg <= 50:
        adjustment = -2.5
    elif 51 <= weight_kg <= 69:
        adjustment = -1.67
    elif 100 <= weight_kg < 2147483647:
        adjustment = 2.5
    return tuple(math.floor(5 + offset + adjustment + 0.5) for offset in BODIES[body])


def _clip(level: int) -> int:
    return min(10, max(0, level))


@dataclass(frozen=True, slots=True)
class Position:
    """Store only computed levels and edits, never weight, body type or code."""

    base: tuple[int, ...]
    posture: str
    general: int = 0
    adjustments: tuple[int, ...] = ZERO

    @property
    def baseline(self) -> tuple[int, ...]:
        return tuple(a + b for a, b in zip(self.base, POSTURES[self.posture], strict=True))

    @property
    def levels(self) -> tuple[float, ...]:
        return tuple(
            _clip(b + self.general + d) / 10
            for b, d in zip(self.baseline, self.adjustments, strict=True)
        )

    def imported(self, code: str) -> Position:
        if len(code) != 7 or not code.isdecimal() or any(ord(char) > 65535 for char in code):
            raise ValueError("Invalid comfort code")
        posture, *digits, check = map(int, code)
        if posture > 2 or (posture + sum(digits)) % 10 != check:
            raise ValueError("Invalid comfort code")
        result = replace(self, posture=("back", "belly", "side")[posture])
        # Subtract the unclipped base. The common delta can exceed the slider range.
        diffs = [d + 1 - b for d, b in zip(digits, result.baseline, strict=True)]
        general = max(0, min(diffs)) + min(0, max(diffs))
        return replace(result, general=general, adjustments=tuple(d - general for d in diffs))

    def edited(self, zone: int, value: float, *, onboarding: bool) -> Position:
        value = snap(value, LEVELS)
        deltas = list(self.adjustments)
        if onboarding:
            # Onboarding passes a one-based number to a zero-based loop.
            # Finishing slider five still sends the unchanged sweep.
            if zone < 5:
                deltas[zone] = math.floor(value + 0.5)
        else:
            i = zone - 1
            # Invert levels() before clipping so the requested target is absolute.
            deltas[i] = round(value * 10) - self.baseline[i] - self.general
        return replace(self, adjustments=tuple(deltas))
