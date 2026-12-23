"""Teralife two-sided massage mattress: plain fixed-length frames without a checksum.

Sides follow the labels on the app's screen. Every setting latches, so there is
no release or STOP frame; power off ends the massage.
"""

from dataclasses import dataclass
from enum import IntEnum
from typing import Final, Literal

type Side = Literal["a", "b"]
type Target = Literal["a", "b", "both"]
SIDES: Final[tuple[Side, Side]] = ("a", "b")
SERVICE: Final = "0000ae01-0000-1000-8000-00805f9b34fb"
CHARACTERISTIC: Final = "0000ae02-0000-1000-8000-00805f9b34fb"

LEVELS: Final = range(1, 21)
ZONES: Final = range(1, 5)
_SIDE: Final[dict[Target, int]] = {"a": 1, "b": 0, "both": 2}
# Side B owns the low half of a zone byte and side A the high half.
_ZONE_SHIFT: Final[dict[Side, int]] = {"a": 4, "b": 0}


class Setting(IntEnum):
    """The three numbered settings of one side."""

    INTENSITY = 0x0F
    SPEED = 0x10
    PROGRAM = 0x11


# One frame for every power on; the mattress decides which sides start.
POWER_ON: Final = bytes.fromhex("05 01 02 C8 C8 03 00 00 00")
_BOTH_OFF: Final = bytes.fromhex("02 02 C8 C8 03 00 00 00")


def level(setting: Setting, side: Side, value: int) -> bytes:
    if value not in LEVELS:
        raise ValueError("Invalid massage level")
    return bytes((3, setting, _SIDE[side], value - 1, 0, 0, 0, 0, 0))


def zone_bit(side: Side, zone: int) -> int:
    if zone not in ZONES:
        raise ValueError("Invalid massage zone")
    return 1 << (zone - 1 + _ZONE_SHIFT[side])


def zones(mask: int) -> bytes:
    """Set every zone of both sides at once."""
    return bytes((2, 0x0A, mask, 0, 0, 0, 0, 0, 0))


def timer(target: Target) -> bytes:
    """Press the timer button. The frame carries no time."""
    return bytes((2, 0x0C, _SIDE[target], 0, 0, 0, 0, 0))


def quantilife(on: bool) -> bytes:
    return bytes((1, 4 if on else 5, 0, 0, 0, 0, 0, 0, 0))


def power_off(target: Target) -> bytes:
    if target == "both":
        return _BOTH_OFF
    return bytes((2, 2, _SIDE[target], 0, 0, 0, 0, 0, 0))


@dataclass(frozen=True, slots=True)
class Status:
    """The 20-byte report. Timers are ``(minutes, seconds)``."""

    on: dict[Side, bool]
    zones: int
    active: int
    levels: dict[tuple[Setting, Side], int]
    quantilife: bool
    frequency: tuple[int, int]
    timer_b: tuple[int, int]


@dataclass(frozen=True, slots=True)
class Continuation:
    """The 13-byte report that carries side A's timer."""

    timer_a: tuple[int, int]
    frequency_decimal: int


def parse(data: bytes) -> Status | Continuation | None:
    """Read a report, which only its length identifies."""
    if len(data) == 13:
        return Continuation((data[0], data[1]), data[5] & 7)
    if len(data) != 20:
        return None
    return Status(
        on={"a": bool(data[5] & 0x20), "b": bool(data[5] & 0x10)},
        zones=data[4],
        active=data[3],
        levels={
            (Setting.SPEED, "b"): (data[6] & 0x7F) + 1,
            (Setting.SPEED, "a"): (data[7] & 0x7F) + 1,
            (Setting.INTENSITY, "b"): (data[8] & 0x7F) + 1,
            (Setting.INTENSITY, "a"): (data[9] & 0x7F) + 1,
            (Setting.PROGRAM, "b"): data[10] + 1,
            (Setting.PROGRAM, "a"): data[11] + 1,
        },
        quantilife=bool(data[12] & 1),
        frequency=(data[14], data[15]),
        timer_b=(data[18], data[19]),
    )
