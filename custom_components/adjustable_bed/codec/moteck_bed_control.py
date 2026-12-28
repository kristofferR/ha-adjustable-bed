"""Moteck Bed Control: eight-byte frames ``B0 08 p0 p1 p2 p3 p4`` and an additive checksum.

``p0`` is the opcode. ``p4`` is the side, 1 or 2, except in a setup or routine frame.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Final

# The UUIDs are the reversed ASCII of MoteckAdv01-JMCF, MoteckSer01-JMCF,
# MoteckCha01-JMCF and MoteckCha02-JMCF.
ADVERTISED: Final = "46434d4a-2d31-3076-6441-6b6365746f4d"
SERVICE: Final = "46434d4a-2d31-3072-6553-6b6365746f4d"
WRITE: Final = "46434d4a-2d31-3061-6843-6b6365746f4d"
NOTIFY: Final = "46434d4a-2d32-3061-6843-6b6365746f4d"

_HEAD: Final = b"\xb0\x08"
_REPORT: Final = b"\xb0\x08\x0f"
# The opcode of the one command frame without a side byte.
ROUTINE: Final = 0x50


class PositionAction(IntEnum):
    """What to do with a stored position."""

    RESET = 0
    RECALL = 1
    SAVE = 2


class Step(IntEnum):
    """What one massage frame does to one zone."""

    OFF = 0x00
    DOWN = 0xFD
    UP = 0xFE
    KEEP = 0xFF


class Light(IntEnum):
    OFF = 0
    ON = 1
    TRIGGER = 2


def _frame(p0: int, p1: int = 0, p2: int = 0, p3: int = 0, p4: int = 0) -> bytes:
    body = _HEAD + bytes((p0, p1, p2, p3, p4))
    return body + bytes((sum(body) & 0xFF,))


# Sent once, when the app adds a bed.
SETUP: Final = _frame(0x01, 0x08)


def motor(up: int, down: int, side: int) -> bytes:
    """Move the motors in ``up`` and ``down``, one bit each. No bits is STOP."""
    return _frame(0x10, up, down, 0, side)


def stop(side: int) -> bytes:
    return motor(0, 0, side)


def position(number: int, action: PositionAction, side: int) -> bytes:
    return _frame(0x30, number, action, 1, side)


def massage(head: Step, legs: Step, side: int) -> bytes:
    return _frame(0x40, head, legs, 0, side)


def wave(number: int, side: int) -> bytes:
    return _frame(0x42, number, 0, 0, side)


def massage_time(minutes: int, side: int) -> bytes:
    return _frame(0x43, minutes // 10, 0, 0, side)


def light_trigger(side: int) -> bytes:
    return _frame(0xC0, 1, Light.TRIGGER, 0, side)


def routine(
    *,
    position: int | None = None,
    zones: int = 0xFF,
    program: int = 0xFF,
    light: Light = Light.OFF,
) -> bytes:
    """A position, massage and the light in one frame, which names no side.

    ``zones`` holds the head level in its low and the leg level in its high nibble.
    ``program`` holds the time in its high nibble, and the wave level or F in its low one.
    """
    return _frame(ROUTINE, 0xFF if position is None else position, zones, program, light)


@dataclass(frozen=True, slots=True)
class Report:
    """The bed's only message. Each side's flags are head and leg massage."""

    in_sync: bool
    massage: tuple[tuple[bool, bool], tuple[bool, bool]]


def parse_report(data: bytes) -> Report | None:
    """The app reads neither the checksum nor the bytes after the flags."""
    if len(data) < 5 or data[:3] != _REPORT:
        return None
    flags = data[4]
    return Report(
        not data[3] & 1,
        ((bool(flags & 1), bool(flags & 2)), (bool(flags & 4), bool(flags & 8))),
    )
