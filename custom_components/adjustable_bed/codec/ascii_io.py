"""Unterminated ASCII output commands shared by CHEERS storage and mattress controllers."""

from typing import Final, Literal

type Direction = Literal["up", "down"]
DIRECTIONS: Final[tuple[Direction, ...]] = ("up", "down")
DIRECTION_OUTPUT: Final[dict[str, int]] = {"up": 2, "down": 3}


def output(direction: str, *, active: bool) -> bytes:
    """Set one output. A press drives it low and release drives it high."""
    return f"AT+IO{DIRECTION_OUTPUT[direction]}={0 if active else 1}".encode("ascii")


def initialize() -> bytes:
    """Build the fixed local BLE initializer sent by CHEERS Smart Butler."""
    return b"AT+AUTH=123456"
