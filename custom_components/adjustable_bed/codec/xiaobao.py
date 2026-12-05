"""Ordinary XiaoBao position, recall, STOP and clock frames."""

from collections.abc import Sequence
from typing import Final

_PREFIX: Final = b"\xaa\x00\x00\x01"
STOP: Final = _PREFIX + b"\x02\x00"
STRETCH: Final = b"\xaa\x00\x00\x09\x01\x08\x00\x00\x00\x80\x00\x00\x00\x00"


def position(word: int) -> bytes:
    """Encode a little-endian position key, including neutral release at zero."""
    return _PREFIX + b"\x01\x04" + word.to_bytes(3, "little") + b"\x00"


def recall(slot: int) -> bytes:
    """Encode a recall selector supplied by the app profile."""
    return _PREFIX + bytes((3, 1, slot))


def save(selector: int) -> bytes:
    """Encode a preset save selector supplied by the app profile."""
    return _PREFIX + bytes((5, 1, selector))


def massage(selector: int) -> bytes:
    """Encode an ordinary massage action."""
    return b"\xaa\x00\x00\x02\x01\x01" + bytes((selector,))


def alarm(fields: Sequence[int]) -> bytes:
    """Encode the one-slot alarm update."""
    if len(fields) != 7:
        raise ValueError("The XiaoBao alarm carries seven field bytes")
    return b"\xaa\x00\x00\x03\x02\x08\x01" + bytes(fields)


def clock(fields: Sequence[int]) -> bytes:
    """Encode the local date, time and GMT offset supplied by the profile."""
    if len(fields) != 8:
        raise ValueError("The XiaoBao clock frame carries eight date and time bytes")
    return b"\xaa\x00\x00\x03\x01\x08" + bytes(fields)


def box_alarm_record(opcode: int, fields: Sequence[int]) -> bytes:
    """Encode a Box Info clock or alarm record with seven fields."""
    if len(fields) != 7:
        raise ValueError("The Box Info record carries seven field bytes")
    return bytes((0xAA, 0, 0, 3, opcode, 7, *fields))


BOX_ALARM_QUERY: Final = b"\x2a\x00\x00\x03\x81\x01\x01"
