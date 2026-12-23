"""Vibra Sonic A5/01 keys and the vibrasonic app’s separate version exchange."""

from typing import Final

from bleak.uuids import normalize_uuid_16

from .richmat import frame

SERVICE: Final = normalize_uuid_16(0xAB00)
WRITE: Final = normalize_uuid_16(0xAB01)
NOTIFY: Final = normalize_uuid_16(0xAB02)
VERSION_QUERY: Final = frame(0x55, 0xAA, 2, 0x04)  # Empty payload, length includes command and sum.


def command(word: int) -> bytes:
    """Encode an unsigned three-byte action and the low byte of its sum."""
    if not 0 <= word <= 0xFFFFFF:
        raise ValueError("Vibra Sonic command must fit in three bytes")
    body = b"\xa5\x01" + word.to_bytes(3, "big")
    return body + bytes((sum(body) & 0xFF, 0xFB))


def firmware_version(data: bytes) -> str | None:
    """Decode one AB02 callback. The app checks the type and range only."""
    if len(data) <= 4 or data[3] != 0x13:
        return None
    size = data[2] - 3
    if not 0 <= size <= len(data) - 4:
        return None
    return data[4 : 4 + size].decode("latin-1")
