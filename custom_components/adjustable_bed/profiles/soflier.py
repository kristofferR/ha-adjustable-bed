"""Direct BLE profile for the Soflier 1.2.3 app (build 23)."""

from __future__ import annotations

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
    "zero_g": (0x00001000, "Zero gravity"),
    "wake": (0x40000000, "Wake"),
    "anti_snore": (0x00008000, "Nursing / Snore"),
    "reading": (0x00002000, "Reading"),
    "tv": (0x00004000, "Movie / TV"),
    "little_swallow": (0x00010000, "Little swallow"),
}
