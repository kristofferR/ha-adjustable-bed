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
QUERY_INTERVAL: Final = 0.1
QUERY_ATTEMPTS: Final = 5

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
    axes: tuple[int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class AccessoryInfo:
    on: bool
    level: int
    minutes: int


type Report = BedInfo | EngineInfo | AccessoryInfo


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
