"""Neuma chamber opcodes and unsigned, untagged query replies."""

from typing import Final, Literal

type Side = Literal["left", "right"]
SIDES: Final[tuple[Side, Side]] = ("left", "right")
LEVELS: Final = range(10, 101, 10)
SERVICE: Final = "1b7e8251-2877-41c3-b46e-cf057c562023"
WRITE: Final = "5e9bf2a8-f93f-4481-a67e-3b2f4a07891a"
READ_SERVICE: Final = "0000180f-0000-1000-8000-00805f9b34fb"
READ: Final = "00002a19-0000-1000-8000-00805f9b34fb"

PRESSURE: Final[dict[Side, bytes]] = {"left": b"\x1b", "right": b"\x1c"}
STATUS: Final[dict[Side, bytes]] = {"left": b"\x1d", "right": b"\x1e"}
COMPLETE: Final[dict[Side, int]] = {"left": 0x8C, "right": 0xB4}


def firmness(side: Side, level: int) -> bytes:
    if level not in LEVELS:
        raise ValueError("Invalid firmness level")
    return bytes(({"left": 2, "right": 14}[side] + level // 10,))


def pressure(reply: bytes) -> int | None:
    """Only the first byte can be a storable pressure, with no known unit."""
    return reply[0] if reply and reply[0] in LEVELS else None
