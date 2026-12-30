"""AI智眠 manufacturer records as split by Bleak, without the two company bytes."""

from __future__ import annotations

from typing import Final

TAGGED: Final = 0x7219
COMPACT: Final = 0xFFFF


def matches(company: int, payload: bytes) -> bool:
    """One format starts with 06 and includes an identifier byte in the company ID."""
    return (
        (company == TAGGED and len(payload) == 34)
        or (company & 0xFF == 0x06 and len(payload) == 24)
        or (company == COMPACT and len(payload) == 6 and payload.startswith(b"\xc0\x00"))
    )


def bed_version(company: int, payload: bytes) -> int | None:
    """Read the layout only when this record alone determines the app's version."""
    if not matches(company, payload):
        return None
    if company == TAGGED and payload[6:8] == b"\x04\x10":
        # Bits 39..35 of the eight-byte big-endian tagged identifier.
        flags = payload[11]
    elif company == COMPACT:
        flags = payload[3]
    else:
        return None

    regions = ((flags >> 3) & 7) + 1
    if flags & 0x40:
        if regions == 4:
            return 412
        if company == TAGGED and regions == 2:
            return 46
        return None  # Other extensions reuse prior state, absent in a scan.
    count = regions * (1 + (flags >> 7))
    if company == TAGGED and count == 3:
        return 43
    return {4: 44, 6: 46, 8: 48, 12: 412}.get(count)
