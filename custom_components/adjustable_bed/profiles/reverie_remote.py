"""The Reverie Remote 1.2 controls shared by Normal and King layouts."""

from typing import Final

from ..codec.reverie import MAX_LIGHT_TIMEOUT
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

NAME: Final = "Reverie"
LABEL: Final = "Reverie Remote app"
TAP_MS: Final = 250
EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)
MOVEMENT: Final = {"back_up": 0x01, "back_down": 0x03, "legs_up": 0x02, "legs_down": 0x04}
HELD_PRESETS: Final = {"flat": 0x05, "zero_gravity": 0x15}
DIRECTIONAL_MASSAGE: Final = {
    "massage_head_up": 0x31,
    "massage_head_down": 0x33,
    "massage_foot_up": 0x32,
    "massage_foot_down": 0x34,
}
MASSAGE_RELEASE: Final = 0x00
WAVES: Final = {"off": 0x35, "1": 0x41, "2": 0x42}
MAX_LIGHT_MINUTES: Final = (MAX_LIGHT_TIMEOUT + 59) // 60
LIGHT_TIMERS: Final = {"Off": 0} | {
    f"{minutes} min": minutes * 60 for minutes in range(1, MAX_LIGHT_MINUTES + 1)
}
