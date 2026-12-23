"""Sleep Smarter's 20-byte frames: an ASCII tag, its arguments, zeros and their sum."""

from datetime import datetime
from typing import Final

SERVICE: Final = "0000f1a0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000f1a1-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000f1a4-0000-1000-8000-00805f9b34fb"
FIRMWARE: Final = "00002a26-0000-1000-8000-00805f9b34fb"

_BODY_LENGTH: Final = 19
# Text the app looks for, in order, before it takes a value for a firmware version.
_OTHER_TAGS: Final = (b"ATCA", b"ATCP", b"ATCX", b"ATCQ", b"XTC", b"ATR")


def _frame(tag: str, *arguments: int) -> bytes:
    body = (tag.encode("ascii") + bytes(value & 0xFF for value in arguments)).ljust(
        _BODY_LENGTH, b"\0"
    )
    return body + bytes((sum(body) & 0xFF,))


def position(head: int, feet: int) -> bytes:
    """Start each motor up (1) or down (-1), or stop it (0)."""
    return _frame("ATCBP", head, feet)


STOP: Final = position(0, 0)


def auto_mode(mode: int) -> bytes:
    """Recall a preset; 0 cancels one."""
    return _frame("ATCBH", mode)


def recall(slot: str) -> bytes:
    return _frame("ATCBM", ord(slot))


def store(slot: str) -> bytes:
    return _frame("ATCBS", ord(slot))


def light(on: bool) -> bytes:
    return _frame("ATCBL", on)


def massage(on: bool) -> bytes:
    return _frame("ATCBG", on)


def massage_timer(step: int) -> bytes:
    return _frame("ATCBGT", step)


def massage_wave(wave: int) -> bytes:
    return _frame("ATCBGW", wave)


def massage_head(level: int) -> bytes:
    return _frame("ATCBGH", level)


def massage_feet(level: int) -> bytes:
    return _frame("ATCBGF", level)


def clock(now: datetime) -> bytes:
    """The clock, in the local time of ``now``."""
    return _frame(
        "ATCD", now.year - 2000, now.month, now.day, now.hour, now.minute, min(now.second, 59)
    )


def parse_firmware(data: bytes) -> str | None:
    """The firmware version, or None for a value the app does not take for one."""
    if b"V" not in data or any(tag in data for tag in _OTHER_TAGS):
        return None
    return data.decode("utf-8", "replace").strip("\0 \r\n") or None
