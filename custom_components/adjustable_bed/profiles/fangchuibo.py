"""纺锤波 1.2.0 (129), a mattress with adjustable firmness on two sides."""

from __future__ import annotations

from typing import Final

APP: Final = "纺锤波 (Fangchuibo)"
# Both are case sensitive in the app.
NAMES: Final = ("FangChuiBo", "FCB")
# The app lists these too, but it is the default name of a common Bluetooth module.
MODULE_NAME: Final = "HLK-BLE"

SOFTEST: Final = 2000
MIDDLE: Final = 3900
FIRMEST: Final = 12000
# Fine steps below 4000, coarse ones above. The app labels 15 levels, -9 to 5.
_FINE, _COARSE = 200, 2000
_COARSE_FROM: Final = 4000
_SOFTER_COARSE_ABOVE: Final = 5500
LEVEL_MIN: Final = -9
LEVEL_MAX: Final = 5

CONNECT_TIMEOUT: Final = 15.0
# From a write's acknowledgement to the state read after it.
READ_DELAY: Final = 0.15
# How long the app waits for the mattress before it reports a failure.
REPLY_SECONDS: Final = 5.0
# This integration's own limits. A missing acknowledgement still leads to a read.
ACK_SECONDS: Final = 1.0
WRITE_TIMEOUT: Final = 3.0


def level(value: int) -> int:
    """The app's label for a register value. It shows nothing beyond either end."""
    if value < _COARSE_FROM:
        return (max(value, SOFTEST) - SOFTEST) // _FINE + LEVEL_MIN
    return min((value - _COARSE_FROM) // _COARSE + 1, LEVEL_MAX)


def set_point(level_: int) -> int:
    """The value of a level, which the app reaches by stepping down from the firmest."""
    if level_ < 1:
        return SOFTEST + (level_ - LEVEL_MIN) * _FINE
    return _COARSE_FROM + (level_ - 1) * _COARSE


def firmer(value: int) -> int:
    value = max(value, SOFTEST)
    return min(FIRMEST, value + (_COARSE if value > _COARSE_FROM else _FINE))


def softer(value: int) -> int:
    value = max(value, SOFTEST)
    return max(SOFTEST, value - (_COARSE if value > _SOFTER_COARSE_ABOVE else _FINE))
