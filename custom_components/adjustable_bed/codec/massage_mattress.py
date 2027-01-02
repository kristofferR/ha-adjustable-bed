"""Massage Mattress notifications. One characteristic value is one report."""

from dataclasses import dataclass
from datetime import date
from struct import Struct
from typing import Final

NOTIFY: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
STATUS: Final = 0x00
EVENT: Final = 0xFF
DETAIL: Final = 0x01
FIRMWARE: Final = 0x21
HISTORY: Final = 0x20
_DAY = Struct(">3B8H")


@dataclass(frozen=True, slots=True)
class Settings:
    mode: int
    intensity: int
    timer: int
    # Only a status report updates the time. A settings event leaves it alone.
    seconds: int | None = None


@dataclass(frozen=True, slots=True)
class Day:
    day: date
    minutes: tuple[int, ...]


def private_history(data: bytes) -> bool:
    """Recognize usage records even when the count or the last row is cut short."""
    return len(data) >= 10 and data[6] == DETAIL and data[9] == HISTORY


def parse(data: bytes) -> Settings | str | tuple[Day, ...] | None:
    """Decode complete fields without treating absent bytes as zero readings."""
    if len(data) < 10:
        return None
    kind, subtype = data[6], data[9]
    if kind == STATUS and len(data) >= 15:
        return Settings(data[10], data[11], data[12], int.from_bytes(data[13:15]))
    if kind == EVENT:
        if subtype == 0x10:
            return Settings(0, 0, 0)
        if subtype != 0x01 and len(data) >= 13:
            return Settings(data[10], data[11], data[12])
    if kind == DETAIL and subtype == FIRMWARE and len(data) >= 13:
        return f"v{data[10]}.{data[11]}.{data[12]}"
    if not private_history(data) or len(data) < 11:
        return None
    end = 11 + data[10] * _DAY.size
    if len(data) < end:
        return None
    days: list[Day] = []
    for year, month, day, *minutes in _DAY.iter_unpack(data[11:end]):
        if year > 99:
            return None
        try:
            when = date(2000 + year, month, day)
        except ValueError:
            return None
        days.append(Day(when, tuple(minutes)))
    return tuple(days)
