"""Ergomotion Sync's dock key carrier and status notifications."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from . import keeson

CLEAR: Final = bytes.fromhex("01 01 B0")
DOCK_UART: Final = keeson.Transport(
    "6e400020-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400021-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400022-b5a3-f393-e0a9-e50e24dcca9e",
)


def dock_key(mask: int) -> bytes:
    """Encode the dock's 05 01 key with a little-endian word and literal zero."""
    return b"\x05\x01" + mask.to_bytes(4, "little") + b"\0"


def snore_setting(level: int) -> bytes:
    """Build the automatic anti-snore setting (off, low, medium, high)."""
    if not 0 <= level <= 3:
        raise ValueError("Invalid anti-snore sensitivity")
    return bytes((7, 6, 0x11, 0xB7, 0x50, 0x40, level, 0, 0))


def snore_level(data: bytes) -> int | None:
    """Read the first B8 marker whose sensitivity field is valid."""
    if len(data) < 14 or data[2] != 0xBA:
        return None
    return next(
        (data[i + 12] for i in range(3, len(data) - 12)
         if data[i] == 0xB8 and data[i + 12] <= 3),
        None,
    )


def firmware_versions(data: bytes) -> tuple[str, str, str] | None:
    """Read the base, snore and voice firmware versions from a complete report."""
    if len(data) < 40 or data[0] not in (len(data) - 1, len(data) - 2):
        return None
    if data[1:3] != b"\x01\xba":
        return None
    base, snore, voice = (".".join(map(str, data[i:i + 3])) for i in (21, 34, 37))
    return base, snore, voice


def timer_bucket(seconds: int) -> int:
    """Massage timer indicator, bucketed by whole minutes."""
    return min(30, ((max(0, seconds) // 60 + 9) // 10) * 10)


@dataclass(frozen=True, slots=True)
class Status:
    seconds: int
    light: bool | None = None


def massage_status(data: bytes, *, skin: bool, dock: bool) -> Status | None:
    """Decode the A/B/C and Skin consumers, retaining ignored values."""
    if (skin or dock) and len(data) >= 10 and data[2] == 0xBA:
        field = int.from_bytes(data[6:10], "little", signed=True)
        seconds = (-1 if field < 0 else 1) * (abs(field) // 100)
        if skin:
            return Status(seconds, bool(data[3]) if data[3] in (0, 1) else None)
        return Status(seconds) if seconds >= 0 else None
    if skin and len(data) >= 14:
        return Status(int.from_bytes(data[2:4], "big"), bool(data[13]) if data[13] in (0, 1) else None)
    if not (skin or dock) and len(data) >= 5:
        return Status(int.from_bytes(data[3:5], "big"))
    return None
