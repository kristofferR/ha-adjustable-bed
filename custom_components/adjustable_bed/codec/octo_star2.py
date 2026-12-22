"""Octo Star2 ``68 … 16`` key frames, shared by the Star2 remote and its brand apps.

A frame is ``68``, then ASCII-like digits, then ``16``. Every digit is one
nibble OR ``30``, high nibble first, so A-F become ``3A``-``3F`` and never the
letters. The digits are a fixed 32-bit address, the constant ``1``, the key
code and the low byte of the sum of all digits before it.

There is no STOP or release frame: a motor runs while its key repeats.
"""

from __future__ import annotations

from enum import IntEnum
from typing import Final

_START: Final = 0x68
_END: Final = 0x16
_ADDRESS: Final = 0x01000000
_KEY_COMMAND: Final = 0x1


class Key(IntEnum):
    """Every key code the remotes send."""

    LEGS_UP = 0x04
    BACK_UP = 0x06
    LEGS_DOWN = 0x07
    BACK_DOWN = 0x09
    BACK_LEGS_UP = 0x27
    BACK_LEGS_DOWN = 0x28
    LIGHT = 0x29


def _digits(value: int, count: int) -> bytes:
    return bytes(value >> 4 * index & 0xF | 0x30 for index in reversed(range(count)))


def key_frame(key: Key) -> bytes:
    body = _digits(_ADDRESS, 8) + _digits(_KEY_COMMAND, 1) + _digits(key, 2)
    return bytes((_START, *body, *_digits(sum(body) & 0xFF, 2), _END))
