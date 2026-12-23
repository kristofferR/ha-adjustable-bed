"""Auping Smart Base bed control.

A movement frame has eight bytes: a position for the head, back, legs and one
unused section, then a speed for each. A section with speed zero stays still.
A bed side is selected by its characteristic, never inside the frame. There is
no checksum, acknowledgement frame or notification.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Final, Literal

type Side = Literal["left", "right"]
SIDES: Final[tuple[Side, Side]] = ("left", "right")

_TAIL: Final = "-7570-696e-6743-6f6e6e656374"
INFO_SERVICE: Final = f"53653041{_TAIL}"
INFO: Final = f"43303041{_TAIL}"
CONTROL_SERVICE: Final = f"53653241{_TAIL}"
MOVE: Final[dict[Side, str]] = {"left": f"43323141{_TAIL}", "right": f"43323241{_TAIL}"}
STORE: Final[dict[Side, str]] = {"left": f"43323341{_TAIL}", "right": f"43323441{_TAIL}"}
ALARM_SERVICE: Final = f"53653441{_TAIL}"
ALARM: Final[dict[Side, str]] = {"left": f"43343141{_TAIL}", "right": f"43343241{_TAIL}"}

# The serial number, and the app's Wi-Fi setup: networks in range, the chosen one, its
# password and the bed's IP address. Nothing here uses the last five. Captures hide all.
PRIVATE: Final = frozenset({
    INFO,
    "49bfef84-7ced-401b-aaaf-c3fedb7788a0",
    "df2fd76f-3990-44bb-afd1-ccd059f310c1",
    "2d52e519-6113-4c3d-9335-734243a784a0",
    "ed5fa5a9-8f94-4a2b-b0c2-2ae7cff6b21e",
    "3f3ed2d9-84b5-43b5-b446-d06fd01b4746",
})

SECTIONS: Final = {"head": 0, "back": 1, "legs": 2}
_ALL: Final = range(4)
_FULL: Final = 100
_SLOTS: Final = range(1, 4)
# Position bytes with their own meaning. Slots for both sides are separate from one side's.
_RECALL: Final = 0x80
_BOTH_SIDES: Final = 4
_SNORE_SPEED: Final = 30


def _frame(sections: Iterable[int], position: int, speed: int) -> bytes:
    frame = bytearray(8)
    for section in sections:
        frame[section], frame[4 + section] = position, speed
    return bytes(frame)


def movement(section: str | None, *, up: bool) -> bytes:
    """Start one section, or every section, towards an end. Only STOP ends it early."""
    return _frame(_ALL if section is None else (SECTIONS[section],), _FULL if up else 0, _FULL)


STOP: Final = bytes(8)
ANTI_SNORE: Final = _frame((SECTIONS["back"],), 0xF0, _FULL)
ANTI_SNORE_NUDGE: Final = _frame((SECTIONS["back"],), 0xF1, _SNORE_SPEED)
ANTI_SNORE_LIFT: Final = _frame((SECTIONS["back"],), 0xF2, _SNORE_SPEED)
ANTI_SNORE_LOWER: Final = _frame((SECTIONS["back"],), 0xF3, _SNORE_SPEED)


def _slot(slot: int, both_sides: bool) -> int:
    if slot not in _SLOTS:
        raise ValueError("Invalid preset")
    return slot - 1 + (_BOTH_SIDES if both_sides else 0)


def recall(slot: int, *, both_sides: bool) -> bytes:
    """Move every section to a saved position."""
    return _frame(_ALL, _RECALL + _slot(slot, both_sides), _FULL)


def store(slot: int, *, both_sides: bool) -> bytes:
    """Overwrite a saved position with the current one."""
    return bytes((_slot(slot, both_sides),))


def alarm(seconds: int) -> bytes:
    """One alarm, in seconds since Monday 00:00 UTC, followed by a repetition count of one."""
    return seconds.to_bytes(4, "little", signed=True) + b"\x01"


ALARM_OFF: Final = bytes(5)


def alarm_seconds(weekday: int, minute: int, utc_offset: int) -> int:
    """Local weekday (Monday is 0) and minute of day. The app never wraps this to the week."""
    return weekday * 86400 + minute * 60 - utc_offset


@dataclass(frozen=True, slots=True)
class BedInfo:
    """One bed information read. Motor counts and types are signed bytes."""

    serial: str = field(repr=False)
    software: str
    bed_type: int
    left_motors: int
    right_motors: int
    left_version: int | None = None
    right_version: int | None = None
    remote_1: str | None = None
    remote_2: str | None = None


def bed_info(data: bytes) -> BedInfo:
    """Read the fields. The versions after the motor counts are optional."""
    if len(data) < 93:
        raise ValueError("Bed information is too short")

    def number(offset: int) -> int:
        return int.from_bytes(data[offset : offset + 1], signed=True)

    def text(start: int, end: int) -> str:
        return data[start:end].decode(errors="replace").rstrip("\0")

    size = len(data)
    return BedInfo(
        text(0, 10), text(10, 90), number(90), number(91), number(92),
        number(93) if size > 93 else None,
        number(94) if size > 94 else None,
        text(95, 176) if size >= 176 else None,
        text(176, 256) if size >= 256 else None,
    )
