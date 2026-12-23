"""Lenart wall bed: one-byte commands, a clock, and four values without any framing."""

from datetime import datetime
from enum import IntEnum
from typing import Final, NamedTuple

_SUFFIX: Final = "c48246-774a-8687-ee4b-8ffdba3ada6f"
SERVICE: Final = f"d6{_SUFFIX}"
COMMAND: Final = f"d7{_SUFFIX}"
STATE: Final = f"d8{_SUFFIX}"
CYCLES: Final = f"da{_SUFFIX}"
CLOCK: Final = f"dc{_SUFFIX}"
EVENTS: Final = f"dd{_SUFFIX}"
VERSION: Final = f"e1{_SUFFIX}"

_EVENT_LENGTH: Final = 21
# The app's own short names. It explains none of them.
_EVENT_LABELS: Final = (
    "00", "01", "02", "03", "A1", "A2", "A3", "A4", "C0", "C1", "C2", "C3", "E", "F", "Px",
    "o1", "o2", "XX",
)
_LABELS_WITH_VALUE: Final = ("E", "F")


class Command(IntEnum):
    OPEN = 1
    CLOSE = 2
    CALIBRATE = 3
    STOP = 4


def command(action: Command) -> bytes:
    return bytes((action,))


def clock(now: datetime) -> bytes:
    """Whole UTC seconds since 1970, low byte first."""
    return (int(now.timestamp()) & 0xFFFFFFFF).to_bytes(4, "little")


def parse_version(data: bytes) -> int | None:
    return int.from_bytes(data[:2], "little") if data else None


def parse_cycles(data: bytes) -> int | None:
    """The app reads one byte, whatever the length."""
    return data[0] if data else None


class Event(NamedTuple):
    """One log record. Its codes have no known meaning."""

    seconds: int
    code: int
    value: int

    @property
    def label(self) -> str:
        if self.code >= len(_EVENT_LABELS):
            return f"U{self.code}"
        label = _EVENT_LABELS[self.code]
        return f"{label}{self.value}" if label in _LABELS_WITH_VALUE else label


def parse_event(data: bytes) -> Event | None:
    """One record, or None for the short value that ends the log."""
    if len(data) < _EVENT_LENGTH:
        return None
    return Event(int.from_bytes(data[:8], "little", signed=True), data[16], data[20])
