"""Softide's 28-byte EE BB controls, EF 02 names and FFF2 timer replies."""

from datetime import datetime
from functools import reduce
from operator import xor
from typing import Final

INFO: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fff2-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fff6-0000-1000-8000-00805f9b34fb"
CHARACTERISTICS: Final = frozenset((INFO, NOTIFY, WRITE))

NAME_PREFIX: Final = b"\xef\x02"
MAX_NAME_LENGTH: Final = 14
NAME_TRIM: Final = "".join(map(chr, range(33)))
_TIMER_MINUTES: Final = {0xFF: 0, 1: 10, 2: 20, 3: 30}


def control(side: int, key: int, now: datetime) -> bytes:
    """Encode a key and a single snapshot of the configured local clock."""
    clock = bytes(((now.year - 2000) & 0xFF, now.month, now.day, now.hour, now.minute, now.second))
    body = bytes((0xEE, 0xBB, side, key)) + bytes(3) + clock + b"\xff" * 5 + bytes(7)
    prefix = body + bytes((sum(body) & 0xFF,))
    # The fixed FF bytes determine the OR byte. The XOR includes the sum.
    return prefix + bytes((0xFF, reduce(xor, prefix)))


def rename(name: str) -> bytes:
    """Reproduce the app's Java string-length copy, including truncation."""
    name = name.strip(NAME_TRIM)
    count = len(name.encode("utf-16-le")) // 2
    if not 1 <= count <= MAX_NAME_LENGTH:
        raise ValueError("Name must contain 1 to 14 UTF-16 code units")
    prefix = (NAME_PREFIX + name.encode("utf-8")[:count]).ljust(17, b"\x00")
    return prefix + bytes((~sum(prefix) & 0xFF,))


def timer_minutes(data: bytes) -> int | None:
    """Decode just the timer status from a complete characteristic value."""
    if len(data) != 16 or data[13] & 0x20:
        return None
    return _TIMER_MINUTES.get(data[14])
