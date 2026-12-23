"""GhostBed Massage Topper frames: a fixed header, a command, a length and its data.

Numbers are little-endian and nothing is checksummed. A reply repeats the
command it answers in the sixth byte. The app checks nothing else in it.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum
from typing import Final

SERVICE: Final = "0000ff00-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000ff01-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000ff02-0000-1000-8000-00805f9b34fb"

_HEADER: Final = b"\x51\x98\x00\x01\x00"


class Key(IntEnum):
    """One button. Off and on are separate keys; pause and heating toggle, the last two step."""

    OFF = 0x00
    ON = 0x01
    PAUSE = 0x02
    VIBRATION = 0x03
    HEATING = 0x04
    STRETCH = 0x05
    SLEEP = 0x06
    WAVE = 0x07
    MEDITATE = 0x08
    SHOULDER_BACK = 0x09
    LEGS = 0x0A
    THIGH_LUMBAR = 0x0B
    TIMER = 0x0C
    INTENSITY = 0x0D


def _frame(command: int, data: bytes = b"") -> bytes:
    return _HEADER + bytes((command, len(data))) + data


STATUS: Final = _frame(0)


def key(pressed: Key) -> bytes:
    return _frame(1, bytes((pressed,)))


def clock(utc: datetime) -> bytes:
    return _frame(4, struct.pack("<H5B", *utc.timetuple()[:6]))


def start(vibration: int, heating: bool, mode: int, intensity: int, time: int) -> bytes:
    """Run a program with every setting given: not paused, and with the power on."""
    return _frame(5, bytes((vibration, heating, mode, intensity, time, False, True)))


@dataclass(frozen=True, slots=True)
class Status:
    vibration: int
    heating: bool
    mode: int
    intensity: int
    time: int
    paused: bool
    power: bool
    # The reply to ``start`` carries no temperature.
    celsius: float | None = None


def parse(data: bytes) -> Status | None:
    """Read a status, key or start reply. Anything else, or a cut-off one, is None."""
    if len(data) >= 18 and data[5] in (0, 1):
        celsius = struct.unpack_from("<f", data, 7)[0]
        settings = data[11:18]
    elif len(data) >= 14 and data[5] == 5:
        celsius = math.nan
        settings = data[7:14]
    else:
        return None
    vibration, heating, mode, intensity, time, paused, power = settings
    return Status(
        vibration,
        bool(heating),
        mode,
        intensity,
        time,
        bool(paused),
        bool(power),
        celsius if math.isfinite(celsius) else None,
    )
