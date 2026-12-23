"""Leisi (蕾丝智慧睡眠V8) bed control.

A frame is ``05``, a function code, its data, an XOR over everything before it
and ``0D``. The bed sends nothing back about its controls.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import time
from functools import reduce
from operator import xor
from typing import Final

_HEAD: Final = 0x05
_TAIL: Final = 0x0D
_CONTROL: Final = 0x0A
WAKE: Final = 0x0E
SLEEP: Final = 0x1E
_SNORE: Final = 0x2E


def _frame(function: int, data: Iterable[int]) -> bytes:
    body = bytes((_HEAD, function, *data))
    return body + bytes((reduce(xor, body), _TAIL))


def _bcd(value: int) -> int:
    return value // 10 << 4 | value % 10


def _hour_minute(at: time) -> tuple[int, int]:
    return _bcd(at.hour), _bcd(at.minute)


def control(opcode: int) -> bytes:
    """One key: a movement, a preset, massage, the light or a side."""
    return _frame(_CONTROL, (opcode,))


STOP: Final = control(0)


def timer(function: int, now: time, at: time, *, enabled: bool) -> bytes:
    """Save the wake or sleep time, together with the current time."""
    return _frame(
        function, (*_hour_minute(now), _bcd(now.second), *_hour_minute(at), int(enabled), 0)
    )


def snore_response(
    start: time, end: time, *, enabled: bool, sensitivity: int, grade: int = 0
) -> bytes:
    """Save the hours in which the bed reacts to snoring. The app has no control for the grade."""
    return _frame(
        _SNORE, (*_hour_minute(start), *_hour_minute(end), 0, int(enabled), sensitivity, grade)
    )
