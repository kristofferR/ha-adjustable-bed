"""Ortho-Well 2.0.151 and OrthoWell Smart 3.0.7: zones, sides, modes and timing."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Final

from ..codec.orthowell import SIDES, Side
from ..const import BED_TYPE_ORTHO_WELL, BED_TYPE_ORTHOWELL_SMART

type Pair = tuple[int, int]

LETTER_PREFIX: Final = "DG-"
CHANNEL_PREFIX: Final = "DG+"
# A pump keeps this name until OrthoWell Smart renames it. The app never controls it before.
FACTORY_PREFIX: Final = "2618BL-"

# The dialect of an OrthoWell Smart pump, by its Bluetooth name.
LETTER: Final = "dg_minus"
CHANNEL: Final = "dg_plus"
DIALECTS: Final = {
    CHANNEL: "The pump's Bluetooth name starts with DG+",
    LETTER: "The pump's Bluetooth name starts with DG-",
}


@dataclass(frozen=True, slots=True)
class Mode:
    """Two pressures the app keeps on the phone, with the ones it starts with."""

    label: str
    pressures: Pair


@dataclass(frozen=True, slots=True)
class App:
    label: str
    prefixes: tuple[str, ...]
    # What the letters L and R, or channels 0 and 1, are on this mattress.
    zones: dict[Side, str]
    modes: dict[str, Mode]
    # Seconds after each query, and from a target until its first report counts.
    query_gap: float
    target_gap: float


APPS: Final[dict[str, App]] = {
    BED_TYPE_ORTHO_WELL: App(
        "Ortho-Well",
        (LETTER_PREFIX,),
        {"left": "shoulder", "right": "pelvic"},
        {"sleep": Mode("Sleep mode", (25, 25)), "day": Mode("Day mode", (40, 40))},
        query_gap=1.0,
        target_gap=1.3,
    ),
    BED_TYPE_ORTHOWELL_SMART: App(
        "OrthoWell Smart",
        (CHANNEL_PREFIX, LETTER_PREFIX),
        {"left": "left", "right": "right"},
        {"day": Mode("Day mode", (40, 40)), "night": Mode("Night mode", (20, 20))},
        query_gap=1.5,
        target_gap=1.0,
    ),
}

STATUS_INTERVAL: Final = 0.5
IDLE_INTERVAL: Final = 0.1
# How long the apps wait for a settled answer to a query.
REFRESH_WAIT: Final = 10.5
# Ortho-Well waits for a target without a limit. OrthoWell Smart sends the next one
# after a minute, even to a pump that still moves. Here the move ends and is stopped.
PATIENCE: Final = 600
# How old the pressures may be when a move starts. Older ones are read again first.
RECENT: Final = 60
STEP: Final = 5
# A button press without a hold. The app's shortest press.
PRESS_MS: Final = 1000


def pump_name(names: Iterable[str | None]) -> str | None:
    """The first of these names, newest first, that is one of a pump."""
    prefixes = (CHANNEL_PREFIX, LETTER_PREFIX, FACTORY_PREFIX)
    return next((name for name in names if name and name.startswith(prefixes)), None)


def dialect(name: str | None) -> str | None:
    """The dialect a renamed OrthoWell Smart pump speaks."""
    for prefix, key in ((CHANNEL_PREFIX, CHANNEL), (LETTER_PREFIX, LETTER)):
        if (name or "").startswith(prefix):
            return key
    return None


def steps(start: dict[Side, int], goal: dict[Side, int]) -> Iterator[tuple[Side, int]]:
    """OrthoWell Smart's targets, left before right.

    Both sides move in turn, at most five at a time. A side whose other half is
    done goes the rest of the way at once.
    """
    now = dict(start)
    while now != goal:
        for side in SIDES:
            other = SIDES[side == "left"]
            distance = goal[side] - now[side]
            if now[other] != goal[other]:
                distance = max(-STEP, min(STEP, distance))
            if distance:
                now[side] += distance
                yield side, now[side]
