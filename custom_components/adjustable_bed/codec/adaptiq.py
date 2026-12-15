"""Adaptiq Sleep. Each characteristic selects one bare little-endian value."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Final


def characteristic(index: int, group: int) -> str:
    return f"9987f29a-{index:04x}-{group:04x}-a9d3-3fcc1d77aa8e"


CURRENT: Final = tuple(characteristic(i, 0) for i in range(1, 10, 2))
TARGET: Final = tuple(characteristic(i, 0) for i in range(2, 11, 2))
ACTIVE: Final = characteristic(11, 0)
MODE: Final = characteristic(1, 1)
PLAY: Final = characteristic(2, 1)
DURATION: Final = characteristic(3, 1)
INTENSITY: Final = characteristic(4, 1)
PROGRESS: Final = characteristic(5, 1)
ERRORS: Final = characteristic(1, 3)
WARNINGS: Final = characteristic(2, 3)
SLOTS: Final = {
    "side": characteristic(1, 6),
    "back": characteristic(2, 6),
    "belly": characteristic(3, 6),
}
DETECTION: Final = characteristic(4, 6)
RESULT: Final = characteristic(5, 6)
SERIAL: Final = "00002a25-0000-1000-8000-00805f9b34fb"
FIRMWARE: Final = "00002a26-0000-1000-8000-00805f9b34fb"
WRITERS: Final = frozenset((*TARGET, PLAY, DURATION, INTENSITY, *SLOTS.values(), DETECTION))
PRIVATE: Final = frozenset((*CURRENT, *TARGET, *SLOTS.values(), RESULT, SERIAL))
FEEDBACK: Final = (WRITERS - {PLAY}) | {
    *CURRENT,
    ACTIVE,
    MODE,
    PROGRESS,
    ERRORS,
    WARNINGS,
    RESULT,
    SERIAL,
    FIRMWARE,
}
MATTRESS_CHARACTERISTICS: Final = (FEEDBACK - {SERIAL, FIRMWARE}) | {PLAY}
EMPTY: Final = (0.0,) * 5
FLAGS: Final = {
    ERRORS: (
        "valve",
        "pressure_sensors",
        "motor_controllers",
        "bluetooth",
        "internal",
        "temperature_sensors",
    ),
    WARNINGS: (
        "board_high",
        "valve_high",
        "motor_high",
        "valve_protection",
        "motor_protection",
        "board_overheated",
        "valve_overheated",
        "motor_overheated",
        "overpressure",
        "underpressure",
        "possible_leak",
    ),
}


@dataclass(frozen=True, slots=True)
class Write:
    uuid: str
    data: bytes


def _level(value: float) -> float:
    if not 0 <= value <= 1:
        raise ValueError("Invalid normalized level")
    return value


def target(zone: int, level: float) -> Write:
    if not 1 <= zone <= 5:
        raise ValueError("Invalid zone")
    return Write(TARGET[zone - 1], struct.pack("<f", _level(level)))


def slot(posture: str, values: tuple[float, ...]) -> Write:
    return Write(SLOTS[posture], struct.pack("<5f", *map(_level, values)))


def detection(enabled: bool) -> Write:
    return Write(DETECTION, bytes([enabled]))


def play(mode: int, current: int | None) -> Write:
    return Write(PLAY, bytes([0 if mode == current else mode]))


def duration(minutes: int) -> Write:
    return Write(DURATION, struct.pack("<i", minutes * 60000))


def intensity(value: float) -> Write:
    return Write(INTENSITY, struct.pack("<f", _level(value)))


def read(uuid: str, data: bytes) -> float | bool | int | str | tuple[float, ...] | None:
    """Decode reads and notifications. Only presets require an exact length."""
    if uuid in SLOTS.values():
        if len(data) != 20:
            return EMPTY
        values = struct.unpack("<5f", data)
        return values if all(map(math.isfinite, values)) else None
    if uuid in (SERIAL, FIRMWARE):
        text = data.partition(b"\0")[0].decode("latin1").strip()
        return text.replace("+0", "") if uuid == FIRMWARE else text
    if uuid in (ACTIVE, DETECTION) and data:
        return data[0] == 1
    if uuid in (MODE, RESULT) and data:
        return struct.unpack_from("<b", data)[0]
    if uuid == DURATION and len(data) >= 4:
        return struct.unpack_from("<i", data)[0]
    if uuid in FLAGS and len(data) >= 8:
        return struct.unpack_from("<q", data)[0]
    if uuid in (*CURRENT, *TARGET, INTENSITY, PROGRESS) and len(data) >= 4:
        value = struct.unpack_from("<f", data)[0]
        return value if math.isfinite(value) else None
    return None
