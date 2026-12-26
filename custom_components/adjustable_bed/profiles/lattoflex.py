"""Lattoflex 1.3.1 (11) over the Vibradorm CBI wire format."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum
from typing import Final

from homeassistant.const import CONF_ADDRESS

from ..codec import vibradorm as codec
from ..const import BED_TYPE_LATTOFLEX, CONF_BED_TYPE, CONF_LATTOFLEX_RECEIVER
from ..execution import STREAM_HOLD

EXECUTION: Final = STREAM_HOLD
REFRESH_MS: Final = 100
# Position buttons send their target again for as long as they are held. The bed stops
# without it: "Press and hold the button until the motors have returned."
POSITION_REFRESH_MS: Final = 120
MEMORY_REFRESH_MS: Final = 140
POSITION_PRESS_MS: Final = 1000
POSITION_TAP_MS: Final = 200  # A shorter touch on the card is a press.
QUERY_INTERVAL: Final = 0.1
QUERY_ATTEMPTS: Final = 5
RESET: Final = codec.command(0)
DRAWING_MAX: Final = 250

# Report bit order is also the order of the one-byte engine fields.
DIRECTIONS: Final = {
    "head": (0x03, 0x02),
    "back": (0x0B, 0x0A),
    "legs": (0x09, 0x08),
    "feet": (0x05, 0x04),
    "bed_height": (0x07, 0x06),
}
AXIS_BITS: Final = {axis: 1 << index for index, axis in enumerate(DIRECTIONS)}
AXIS_MASK: Final = sum(AXIS_BITS.values())

type Targets = tuple[int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class FinderPosition:
    name: str
    mask: int
    targets: Targets


FINDER_POSITIONS: Final = (
    FinderPosition("Raised back", 2, (38, 50, 0, 0, 0)),
    FinderPosition("Leg pain position", 2, (100, 0, 238, 213, 0)),
    FinderPosition("Fit a sheet", 8, (125, 125, 75, 175, 0)),
    FinderPosition("Knee support", 2, (0, 0, 63, 50, 0)),
    FinderPosition("Full body stretch", 2, (250, 175, 140, 30, 0)),
    FinderPosition("Raised legs for circulation", 2, (100, 0, 238, 213, 0)),
    FinderPosition("Lower back pain position", 2, (100, 0, 238, 213, 0)),
    FinderPosition("Lumbar relief position", 2, (0, 0, 63, 63, 0)),
    FinderPosition("Getting up", 2, (0, 150, 0, 0, 0)),
    FinderPosition("Heavy legs, short rest", 16, (100, 0, 0, 0, 250)),
    FinderPosition("Heavy legs, longer rest", 16, (50, 0, 0, 0, 100)),
    FinderPosition("Vacuum under the foot of the bed", 2, (0, 250, 250, 250, 250)),
    FinderPosition("Raised legs, longer rest", 16, (50, 0, 0, 0, 100)),
    FinderPosition("Raised legs, short rest", 16, (100, 0, 0, 0, 250)),
    FinderPosition("Relaxation position", 2, (50, 68, 140, 0, 0)),
)
MEMORY_POSITIONS: Final[tuple[Targets, ...]] = (
    (250, 175, 140, 30, 0),
    (100, 0, 238, 213, 0),
    (50, 68, 140, 0, 0),
)


class Family(IntEnum):
    """Leading byte of the four ordinary report families."""

    BED = 0x3D
    ENGINE = 0x3F
    LAMP = 0x11
    HEATING = 0x35


@dataclass(frozen=True, slots=True)
class BedInfo:
    mask: int
    lamp: bool
    heating: bool


@dataclass(frozen=True, slots=True)
class EngineInfo:
    axes: Targets


@dataclass(frozen=True, slots=True)
class AccessoryInfo:
    on: bool
    level: int
    minutes: int


type Report = BedInfo | EngineInfo | AccessoryInfo

MEMORY_SETTINGS: Final = {Family.LAMP: (3, 60), Family.HEATING: (6, 15)}
TIMERS: Final = {
    Family.LAMP: {"Off": 0, **{f"{minutes} min": minutes for minutes in range(2, 61, 2)}},
    Family.HEATING: {f"{minutes} min": minutes for minutes in sorted((1, 15, *range(2, 61, 2)))},
}


def confirmed_receiver(data: Mapping[str, object], address: str) -> bool:
    """Bind the explicit app choice to the saved Bluetooth peer."""
    saved = data.get(CONF_ADDRESS)
    confirmed = data.get(CONF_LATTOFLEX_RECEIVER)
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_LATTOFLEX
        and bool(address)
        and isinstance(saved, str)
        and isinstance(confirmed, str)
        and saved.casefold() == address.casefold() == confirmed.casefold()
    )


def query(family: Family) -> bytes:
    """Build the ordinary read-only request for a report family."""
    return codec.command(Family.BED, bytes((family,)))


def target_frame(targets: Targets) -> bytes:
    """Set the app's five engine targets in report order."""
    return codec.command(0x0E, bytes((1, Family.ENGINE, *targets)))


def drawing_targets(head: int, back: int, legs: int, feet: int, height: int) -> Targets:
    """Convert whole-number drawing percentages, including the inverted foot."""
    head, back, legs, feet, height = (
        (percent * DRAWING_MAX + 50) // 100 for percent in (head, back, legs, feet, height)
    )
    return head, back, legs, DRAWING_MAX - feet, height


def accessory_frame(family: Family, level: int, minutes: int) -> bytes:
    return codec.command(family, bytes((level, minutes)))


def parse_report(data: bytes) -> tuple[Family, Report] | None:
    """Decode app-consumed fields without turning drawing units into travel."""
    match memoryview(data):
        case [Family.BED, mask, lamp, heating, *opaque] if len(opaque) >= 5:
            return Family.BED, BedInfo(mask, lamp == 6, heating == 49)
        case [Family.ENGINE, _, head, back, legs, feet, bed, *_]:
            return Family.ENGINE, EngineInfo((head, back, legs, feet, bed))
        case [Family.LAMP | Family.HEATING as family, on, level, minutes, *_]:
            return Family(family), AccessoryInfo(on == 1, level, minutes)
    return None
