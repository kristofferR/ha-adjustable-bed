"""BTvibro massage commands: ``AT+``, one letter, decimal digits and CR LF.

The line itself is SUTA's text line. The letters and the order of the digits are
this app's own. The unit never answers.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from enum import StrEnum
from typing import Final, Literal

from .suta import text

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"

type Direction = Literal["up", "down"]


class Setting(StrEnum):
    """Settings sent as one number of at least two digits."""

    MASSAGE = "A"
    INTENSITY = "B"
    SLEEP = "D"
    AUTOMATIC = "E"
    LIGHT = "F"
    QUANTUM = "I"
    DYNAMIC = "J"
    PROGRAM = "N"
    SOUND = "O"
    TURBO = "P"
    MASSAGE_MINUTES = "Q"
    HEAT_MINUTES = "T"
    # Two digits pick the heated side. Four move the base, see ``move``.
    HEAT_SIDE = "U"


def setting(key: Setting, value: int) -> bytes:
    return text(f"AT+{key}{value:02d}")


def sides(*, left: bool, right: bool) -> bytes:
    """Switch the massage of each side. The right side comes first."""
    return text(f"AT+K{right:d}{left:d}")


def motors(*, upper: bool, lower: bool) -> bytes:
    """Switch the vibration motors, 4 to 1. Motors 1 and 2 are the upper pair."""
    return text(f"AT+C{lower:d}{lower:d}{upper:d}{upper:d}")


def move(*, upper: Direction | None = None, lower: Direction | None = None) -> bytes:
    """Move the base sections until the next move. Without one, stop both."""
    bits = (lower == "down", lower == "up", upper == "down", upper == "up")
    return text("AT+U" + "".join(f"{bit:d}" for bit in bits))


STOP: Final = move()


def clock(now: datetime) -> bytes:
    return text(f"AT+H{now:%H%M%d%m%Y}")


def alarm(*, enabled: bool, hour: int, minute: int, weekdays: Collection[int]) -> bytes:
    """Store the one weekly alarm. Monday is day 0."""
    days = "".join(f"{day in weekdays:d}" for day in range(7))
    return text(f"AT+G{enabled:02d}{hour:02d}{minute:02d}{days}")
