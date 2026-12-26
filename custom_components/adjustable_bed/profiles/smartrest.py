"""Direct BLE words for Smartrest Motion Bed 1.1.3 (12), table 034."""

from typing import Final

from ..codec import keeson as codec
from ..execution import ExecutionCapabilities

EXECUTION: Final = ExecutionCapabilities(hold="latched")

NAME_FRAGMENT: Final = "FWH"
MOVES: Final = {
    "back_up": codec.HEAD_UP,
    "back_down": codec.HEAD_DOWN,
    "legs_up": codec.FOOT_UP,
    "legs_down": codec.FOOT_DOWN,
    "combined_up": codec.HEAD_UP | codec.FOOT_UP,
    "combined_down": codec.HEAD_DOWN | codec.FOOT_DOWN,
}
PRESETS: Final = {
    "flat": (0x21000002, "Flat"),
    "zero_g": (0x21000001, "Zero gravity"),
    "tv": (0x21000003, "TV"),
}
MEMORY: Final = {1: 0x21000004, 2: 0x21000006}
SAVE_MEMORY: Final = {1: 0x21000013, 2: 0x21000016}
SAVE_ZERO_G: Final = 0x21000011
# SmartSleep schedules the bed's return for the phone's time plus 40 minutes,
# then recalls Zero gravity 300 ms later.
SMART_SLEEP_MINUTES: Final = 40
SMART_SLEEP_OPTIONS: Final = (0, 0, 0, 2)
SMART_SLEEP_RECALL_S: Final = 0.3
