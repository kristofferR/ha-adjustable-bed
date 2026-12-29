"""Okin DotBase seating version request."""

from typing import Final


def version_query() -> bytes:
    """Build the fixed version request with its CRC-8 (polynomial 0x07)."""
    body = bytes((1, 0, 1, 0x16, 3))
    crc = 0
    for value in body:
        crc ^= value
        for _ in range(8):
            crc = ((crc << 1) ^ (0x07 if crc & 0x80 else 0)) & 0xFF
    return bytes((0xA5, 0x5A, crc)) + body


QUERY_VERSION: Final = version_query()
