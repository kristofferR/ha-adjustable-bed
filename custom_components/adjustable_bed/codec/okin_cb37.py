"""Okin CB37 Common wire frames used by the Easy Rest app."""

from collections.abc import Sequence
from typing import Final

FLAT: Final = bytes.fromhex("aa000001030109")
STOP: Final = bytes.fromhex("aa0000010200")
QUERY_ALARM: Final = bytes.fromhex("2a000003810100")
QUERY_CONFIG: Final = bytes.fromhex("2a000005810901ffff00002225124b")
QUERY_SOFTWARE: Final = bytes.fromhex("2a0000058200")


def motion(mask: int) -> bytes:
    return b"\xaa\x00\x00\x01\x01\x04" + mask.to_bytes(4, "little")


def clock(fields: Sequence[int], timezone_hours: int) -> bytes:
    return bytes((0xAA, 0, 0, 3, 1, 8, *fields, timezone_hours & 0xFF))


def alarm(enabled: bool, *, wake: int, hour: int, minute: int) -> bytes:
    return bytes((
        0xAA, 0, 0, 3, 2, 8, 0, 0xFF if enabled else 0,
        wake if enabled else 9, int(enabled), hour if enabled else 0,
        minute if enabled else 0, 0, 0,
    ))
