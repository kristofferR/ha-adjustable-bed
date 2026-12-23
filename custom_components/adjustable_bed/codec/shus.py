"""SHUS comfort frames and incremental BB notifications."""

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum
from functools import reduce
from operator import xor
from typing import Final

WRITE_UUID: Final = "00003001-0606-0505-0404-030302020101"
NOTIFY_UUID: Final = "00003002-0606-0505-0404-030302020101"


class ScheduleKind(IntEnum):
    INFLATION = 0xC8
    AWAKENING = 0xD1


class Mode(IntEnum):
    OFF = 0
    ANTI_SNORE = 1
    CHILD = 4
    PREGNANCY = 8


def _with_xor(frame: bytes) -> bytes:
    return frame + bytes((reduce(xor, frame[1:], 0),))


_GUEST: Final = b"\x01\x00\x00\x00\x01"


def clock(now: datetime, account: bytes = _GUEST) -> bytes:
    """Encode the local clock and the account, which is a fixed guest in SHUS."""
    return _with_xor(
        bytes(
            (
                0xAA,
                0x10,
                0xC3,
                now.year % 100,
                now.month,
                now.day,
                now.hour,
                now.minute,
                now.second,
                0xF1,
            )
        )
        + account
    )


def heartbeat() -> bytes:
    return _with_xor(b"\xaa\x07\xc9\x00\x00\x00")


def heat(level: int) -> bytes:
    return bytes((0xAA, 5, 0xC4, level))


def firmness(left: int, right: int) -> bytes:
    return bytes((0xAA, 6, 0xC5, left, right))


def sections(left: int, right: int, left_waist: int, right_waist: int) -> bytes:
    return bytes((0xAA, 8, 0xC5, left, right, left_waist, right_waist))


def mode(value: int) -> bytes:
    return bytes((0xAA, 10, 0xD8, value, 0, 0, 0, 0, 0))


def schedule(kind: ScheduleKind, hour: int, minute: int, days: int) -> bytes:
    return _with_xor(bytes((0xAA, 8, kind, hour, minute, days, 0)))


def motor_vector(left_head: int, left_foot: int, right_head: int, right_foot: int) -> bytes:
    """Reproduce the app's signed-width hex encoder for offline C7 evidence."""
    fields = (left_head, left_foot, right_head, right_foot)
    encoded = "".join(f"{value & 0xFFFFFFFF:02x}" for value in fields) + "1412"
    return b"\xaa\x08\xc7" + bytes.fromhex(encoded[: len(encoded) // 2 * 2])


@dataclass(frozen=True, slots=True)
class Firmness:
    setpoints: tuple[int, int]
    saved: tuple[int, int]
    current: tuple[int, int]


@dataclass(frozen=True, slots=True)
class Body:
    heat: int
    firmness: Firmness
    # The left sleeper's heart and breathing rates.
    heart: int = 0
    breath: int = 0


@dataclass(frozen=True, slots=True)
class Vitals:
    """The right sleeper's heart and breathing rates."""

    heart: int
    breath: int


@dataclass(frozen=True, slots=True)
class Waist:
    firmness: Firmness
    # Anti-snore lift strength, in the longer report only.
    anti_snore: int | None = None


@dataclass(frozen=True, slots=True)
class Schedule:
    hour: int
    minute: int
    days: int


@dataclass(frozen=True, slots=True)
class Settings:
    positions: tuple[int, int, int, int]
    mode: int
    inflation: Schedule
    lift_time: int
    awakening: Schedule


@dataclass(frozen=True, slots=True)
class Status:
    opcode: int
    value: int


type Notification = Body | Vitals | Waist | Settings | Status

_STATE_MIN_LENGTH: Final = {1: 18, 3: 19, 5: 18, 6: 11}


def _signed(value: int) -> int:
    return value - 256 if value > 127 else value


def _firmness(frame: bytearray, start: int) -> Firmness:
    return Firmness(
        (frame[start], frame[start + 1]),
        (frame[start + 2], frame[start + 3]),
        (_signed(frame[start + 4]), _signed(frame[start + 5])),
    )


def _decode(frame: bytearray) -> Notification | None:
    opcode, subtype = frame[2:4]
    if opcode in (0x24, 0x28) and len(frame) >= 5:
        return Status(opcode, _signed(subtype))
    if opcode != 0x31 or len(frame) < _STATE_MIN_LENGTH.get(subtype, 256):
        return None
    if subtype == 1:
        return Body(frame[4], _firmness(frame, 5), frame[12], frame[13])
    if subtype == 3:
        return Vitals(frame[9], frame[10])
    if subtype == 6:
        return Waist(_firmness(frame, 4), frame[10] if len(frame) > 11 else None)
    return Settings(
        (frame[4], frame[5], frame[6], frame[7]),
        frame[8],
        Schedule(frame[9], frame[10], frame[11]),
        frame[12],
        Schedule(frame[14], frame[15], frame[16]),
    )


class Stream:
    """Decode declared-length records, keeping at most one incomplete record."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> list[Notification]:
        self._buffer.extend(chunk)
        records: list[Notification] = []
        start = 0
        while (start := self._buffer.find(0xBB, start)) >= 0:
            if len(self._buffer) - start < 2:
                break
            length = self._buffer[start + 1]
            if length < 4:
                start += 1
                continue
            if len(self._buffer) - start < length:
                break
            if (record := _decode(self._buffer[start : start + length])) is not None:
                records.append(record)
            start += length
        if start == -1:
            self._buffer.clear()
        elif start > 0:
            del self._buffer[:start]
        return records
