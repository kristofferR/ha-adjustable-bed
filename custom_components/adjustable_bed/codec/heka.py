"""HEKA mattress commands and per-notification decoding. No fragment reassembly."""

from typing import Final

VERSION: Final = b"\xa5\xa5\x0d"
INITIALIZE: Final = b"\xa5\xa5\x17"
ACTIVATION: Final = b"\x8e\x5a\x45"
CHILD: Final = b"\x8e\x5a\x20"
PRESENCE: Final = b"\x8e\x5a\x27"
TEMPERATURE: Final = b"\x8e\x5a\x49"
MODE: Final = b"\x8e\x5a\x4a"
WORK: Final = b"\x8e\x5a\x4c"
LUMBAR: Final = b"\x8e\x5a\x50"
WEIGHTS: Final = b"\x8e\x5a\x51"
SCENE: Final = b"\x8e\x5a\x53"
PROFILE: Final = b"\x8e\x5a\x54"
COLUMN: Final = b"\x8e\x5a\x55"
WAIST: Final = b"\x8e\x5a\x57"
PUMP: Final = b"\x8e\x5a\x58"
OCCUPANCY: Final = b"\x8e\x5a\x61"
STATUS: Final = b"\x8e\x5a\x62"
LEVEL: Final = b"\x0e\x20\x01"
LEVEL_DONE: Final = b"\x0e\x20\x10"
UPLOAD: Final = b"\x1e\x10\x0a"
POSTURE: Final = b"\x0e\x20\x02"
CONFIRM: Final = b"\x0e\x20\xa3"
STABLE: Final = b"\x0e\x20\xa0"
MISMATCH: Final = b"\x0e\x20\xa1"
MOVING: Final = b"\x0e\x20\xa2"
LEFT_BED: Final = b"\x0e\x20\xa4"
ADJUSTING: Final = b"\x0e\x20\x05"
ADJUSTED: Final = b"\x0e\x20\x07"

STUDY_EVENTS: Final = (STABLE, MISMATCH, MOVING, LEFT_BED, ADJUSTING, ADJUSTED)
_PRIMARY: Final = {CHILD, TEMPERATURE, LUMBAR, WEIGHTS, POSTURE, CONFIRM, UPLOAD, *STUDY_EVENTS}
_SHARED: Final = {
    VERSION,
    INITIALIZE,
    ACTIVATION,
    PRESENCE,
    MODE,
    WORK,
    SCENE,
    PROFILE,
    COLUMN,
    WAIST,
    PUMP,
    OCCUPANCY,
    STATUS,
    LEVEL,
    LEVEL_DONE,
}


def frame(head: bytes, *fields: int) -> bytes:
    """Fields include read/write and side selectors, in transmission order."""
    body = (head + bytes(value & 255 for value in fields)).ljust(
        9 if head == LUMBAR and fields and fields[0] == 1 else 7, b"\0"
    )
    return body + sum(body).to_bytes(2, "big")


def accepts(data: bytes, secondary: bool) -> bool:
    head = data[:3]
    return head in _SHARED or (not secondary and head in _PRIMARY)


def public_reply(data: bytes) -> bool:
    """Complete version or initialization replies on a shared receiver name."""
    return (len(data) == 6 and data.startswith(VERSION)) or data == INITIALIZE + b"\x01"


def pressure(payload: bytes) -> tuple[int, ...]:
    if not payload:
        return ()
    if payload[0] == 0:
        return tuple(payload[1:16]) if len(payload) >= 16 else ()
    if payload[0] not in (1, 2, 3):
        return ()
    return tuple(
        int.from_bytes(payload[i : i + 2], "big", signed=True)
        for i in range(1, len(payload) - 1, 2)
    )


def weights(payload: bytes) -> tuple[int, ...]:
    if len(payload) < 13 or payload[0] > 5:
        return ()
    words = (int.from_bytes(payload[i : i + 2], "big") for i in range(1, 13, 2))
    return tuple(word - 65536 if word >= 0xA000 else word for word in words)


def private(data: bytes) -> bool:
    """Also protect reports captured without a configured controller."""
    return data.startswith((b"\x8e\x5a", b"\x0e\x20", b"\x1e\x10", b"\xea\xea", b"\xee\xee"))
