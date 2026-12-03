"""Unterminated ASCII output commands for the CHEERS mattress controller."""

from typing import Final

DIRECTION_OUTPUT: Final = {"up": 2, "down": 3}


def output(direction: str, *, active: bool) -> bytes:
    """Set one output. A press drives it low and release drives it high."""
    return f"AT+IO{DIRECTION_OUTPUT[direction]}={0 if active else 1}".encode("ascii")


def initialize() -> bytes:
    """Build the fixed local BLE initializer sent by CHEERS Smart Butler."""
    return b"AT+AUTH=123456"
