"""INTEX Air Mattress Remote. Length excludes the header, checksum is modulo 255."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum
from typing import Final

SERVICE: Final = "0000fee0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fee2-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fee4-0000-1000-8000-00805f9b34fb"


class Screen(IntEnum):
    SIMPLE = 0xF1
    BED = 0xF2
    MEDIUM = 0xF5


class Side(IntEnum):
    LEFT = 0xA1
    RIGHT = 0xA2


def checked(body: bytes) -> bytes:
    return body + bytes([255 - sum(body) % 255])


def key(screen: Screen, mask: int) -> bytes:
    return checked(bytes((0x88, 0x88, 6, screen, 1, mask, 0)))


def pressure(screen: Screen, side: Side, value: int) -> bytes:
    if screen == Screen.SIMPLE or (
        screen == Screen.MEDIUM and (side != Side.LEFT or value not in range(0, 101, 10))
    ):
        raise ValueError("Invalid pressure setting")
    return checked(bytes((0x88, 0x88, 6, screen, 0x0C, side, value)))


def clock(local: datetime) -> bytes:
    return checked(b"\x88\x88\x09\xf5\x88" + bytes.fromhex(local.strftime("%M%H%d%m%y")))


class Stream:
    """Keep only this subscription's partial frame. Never expose the mutable buffer."""

    def __init__(self) -> None:
        self._pending = bytearray()

    def feed(self, chunk: bytes) -> Iterator[bytes]:
        buf = self._pending
        buf.extend(chunk)
        while buf:
            start = buf.find(b"\xff\xff")
            if start < 0:
                buf[:] = b"\xff" if buf[-1] == 255 else b""
                return
            del buf[:start]
            if len(buf) < 3:
                return
            if not 4 <= buf[2] <= 99:
                del buf[0]
                continue
            end = buf[2] + 2
            if len(buf) < end:
                return
            frame = bytes(buf[:end])
            del buf[:end]
            if checked(frame[:-1]) == frame:
                yield frame[4:-1]


@dataclass(frozen=True, slots=True)
class Status:
    active: int
    held: int
    pressures: tuple[int, ...] = ()

    @property
    def band(self) -> str:
        value = self.pressures[0]
        return "low" if value < 35 else "high" if value > 60 else "medium"

    @property
    def indicated_side(self) -> str:
        return "right" if self.active & 64 else "left" if self.active & 32 else "none"


def status(screen: Screen, payload: bytes) -> Status | None:
    """Payload starts with the opcode. The preceding byte is not a screen check."""
    if not payload or payload[0] != 1:
        return None
    if screen == Screen.BED:
        return Status(payload[3], payload[4], tuple(payload[1:3])) if len(payload) >= 5 else None
    if len(payload) < 4:
        return None
    return Status(payload[2], payload[3], (payload[1],) if screen == Screen.MEDIUM else ())
