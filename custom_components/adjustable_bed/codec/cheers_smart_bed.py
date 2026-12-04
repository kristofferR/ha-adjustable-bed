"""ASCII output commands for the CHEERS Smart Bed storage-bed route."""

from typing import Final, Literal

SERVICE_UUID: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
WRITE_UUID: Final = "0000fff3-0000-1000-8000-00805f9b34fb"

type Direction = Literal["up", "down"]
DIRECTIONS: Final[tuple[Direction, ...]] = ("up", "down")


def movement(direction: Direction, *, pressed: bool) -> bytes:
    """Drive the direction's active-low output at a touch edge."""
    channel = 2 if direction == "up" else 3
    level = 0 if pressed else 1
    return f"AT+IO{channel}={level}".encode("ascii")
