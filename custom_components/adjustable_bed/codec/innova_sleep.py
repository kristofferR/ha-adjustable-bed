"""The frame of the INNOVA Sleep System and M-Motion Bed apps.

Every frame is ``A5 5A 01 01 length opcode_hi opcode_lo data checksum``. The
length counts the bytes after it, checksum included. A key frame's one data byte
is a running counter. M-Motion Bed ends its alarm and clock data with that counter
too. INNOVA Sleep System sends a zero there.

An opcode means different things on different beds, so their names belong to
the profile. Okin ORE frames also start with A5 5A, but carry the checksum
third and have no counter.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from .keeson import checked

SERVICE: Final = "0000fe60-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fe61-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fe62-0000-1000-8000-00805f9b34fb"

_START: Final = b"\xa5\x5a"
STOP: Final = 0x0000
_ALARM_QUERY: Final = 0x6000
_ALARM_SET: Final = 0x6001
_CLOCK: Final = 0x6002

WEEKLY: Final = 0x80
MASSAGE_HEAD: Final = 0x10
MASSAGE_FOOT: Final = 0x20


def _frame(opcode: int, data: bytes) -> bytes:
    return checked(_START + bytes((1, 1, len(data) + 3)) + opcode.to_bytes(2, "big") + data)


def key(opcode: int, counter: int) -> bytes:
    """One key, save or STOP frame. The counter is sent as its low byte."""
    return _frame(opcode, bytes((counter & 0xFF,)))


def day_bit(day: datetime) -> int:
    """The alarm's bit for a weekday, Sunday first."""
    return 1 << day.isoweekday() % 7


def alarm(hour: int, minute: int, repeat: int, action: int, counter: int = 0) -> bytes:
    """Store the alarm. ``repeat`` holds the day bits, plus WEEKLY to repeat them."""
    return _frame(_ALARM_SET, bytes((hour, minute, repeat, action, counter & 0xFF)))


ALARM_OFF: Final = alarm(0, 0, 0, 0)


def alarm_query(counter: int = 0) -> bytes:
    """Ask for the stored alarm."""
    return key(_ALARM_QUERY, counter)


ALARM_QUERY: Final = alarm_query()


def clock(now: datetime, counter: int = 0) -> bytes:
    """Set the bed's clock to a local time."""
    return _frame(_CLOCK, bytes((
        now.year - 1900, now.month, now.isoweekday() % 7, now.day,
        now.hour, now.minute, now.second, counter & 0xFF,
    )))


@dataclass(frozen=True, slots=True)
class AlarmState:
    hour: int
    minute: int
    repeat: int
    action: int

    @property
    def enabled(self) -> bool:
        return self.repeat != 0


def parse_alarm(data: bytes) -> AlarmState | None:
    """Read the stored alarm, checking only the bytes the app checks."""
    if len(data) < 11 or data[:2] != _START or data[6] != 1:
        return None
    return AlarmState(*data[7:11])
