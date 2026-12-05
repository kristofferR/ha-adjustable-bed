"""Reverie Protocol 108 XOR commands and Remote's unchecked light fields."""

from collections.abc import Iterable
from math import exp
from typing import Final

from .personal_comfort import xor

PREFIX: Final = 0x55
LIGHT_BRIGHTNESS: Final = 0x5A
LIGHT_TIMEOUT: Final = 0x5F
MAX_LIGHT_TIMEOUT: Final = 0xFFFF
MAX_LIGHT_PROGRESS: Final = 10


def frame(payload: Iterable[int]) -> bytes:
    """Encode the payload between the Protocol 108 prefix and XOR byte."""
    body = bytes(payload)
    return xor(body[0], body[1:]) if body else xor(None)


def nightlight_brightness(progress: int) -> bytes:
    """Encode the app's nonlinear brightness setting as an unsigned word."""
    value = int(exp(10.373459 * (0.47 * (progress / MAX_LIGHT_PROGRESS) + 0.53)))
    return bytes((PREFIX, LIGHT_BRIGHTNESS)) + value.to_bytes(2, "big")


def nightlight_timeout(seconds: int) -> bytes:
    """Encode a saturated timeout, including zero for Off."""
    return bytes((PREFIX, LIGHT_TIMEOUT)) + min(seconds, MAX_LIGHT_TIMEOUT).to_bytes(2, "big")
