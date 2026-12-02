"""Direct BLE profile for the Gardaflex 1.0.7 app (build 7)."""

from typing import Final

from ..codec import keeson as codec
from ..execution import ExecutionCapabilities

MOVES: Final = {
    "back_up": codec.HEAD_UP,
    "back_down": codec.HEAD_DOWN,
    "legs_up": codec.FOOT_UP,
    "legs_down": codec.FOOT_DOWN,
}
EXECUTION: Final = ExecutionCapabilities(hold="stream", hold_controls=frozenset(MOVES))
PRESETS: Final = {
    "flat": (0x08000000, "Flat"),
    "sleep_assist": (0x00008000, "Sleep assist"),
    "tv": (0x00004000, "Movie mode"),
    "zero_g": (0x00001000, "Zero gravity"),
}
ALL_MASSAGE_ON: Final = 0x00000100
