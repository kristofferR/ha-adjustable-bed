"""Wire records for TSI RFP 1.0.3 (16)."""

from __future__ import annotations

from typing import Final

from .okin_nframe import parameter_record

STATUS: Final = bytes(4)
LIGHT_TOGGLE: Final = bytes.fromhex("00 02 00 00")


def next_csn(previous: int) -> int:
    """Advance the unsigned sequence byte, skipping zero on the wire."""
    return previous % 255 + 1


def frame(csn: int, side: int, key: bytes, parameter: int | None = None) -> bytes:
    """Encode a stamped TSI command, with the optional low parameter byte."""
    if len(key) != 4:
        raise ValueError("TSI RFP command keys contain four bytes")
    tail = () if parameter is None else (parameter & 0xFF,)
    return parameter_record(csn, (0x04, side, *key, *tail), size=8 + len(tail))


def status_light(data: bytes | bytearray) -> bool | None:
    """Return the app's light bit from one complete zero-key notification."""
    # The first byte is a tag in the app, independent of the buffer length.
    if len(data) < 26 or data[0] not in (0x20, 0x24, 0x28) or data[4:8] != STATUS:
        return None
    return bool(data[12] & 1)
