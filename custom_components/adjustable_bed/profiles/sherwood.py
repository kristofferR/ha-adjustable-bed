"""Direct BLE controls from SHERWOOD BEDDING 1.0 (5)."""

from typing import Final

from ..codec import keeson as codec
from ..execution import ExecutionCapabilities

MOVES: Final = {
    "back_up": codec.HEAD_UP,
    "back_down": codec.HEAD_DOWN,
    "legs_up": codec.FOOT_UP,
    "legs_down": codec.FOOT_DOWN,
    "tilt_up": codec.TILT_UP,
    "tilt_down": codec.TILT_DOWN,
    "lumbar_up": codec.LUMBAR_UP,
    "lumbar_down": codec.LUMBAR_DOWN,
    "lounge": 0x00002000,
    "tv": 0x00004000,
}
HELD_PRESETS: Final = {"lounge": "Lounge", "tv": "TV"}
EXECUTION: Final = ExecutionCapabilities(hold="stream", hold_controls=frozenset(MOVES))

RESET: Final = 0x08001000
PRESETS: Final = {
    "zero_g": (0x00001000, "Zero gravity"),
    "flat": (0x08000000, "Flat"),
}
MASSAGE: Final = {
    "massage_head_up": (0x00000800, "Head massage increase"),
    "massage_head_down": (0x00800000, "Head massage decrease"),
    "massage_foot_up": (0x00000400, "Foot massage increase"),
    "massage_foot_down": (0x01000000, "Foot massage decrease"),
    "massage_wave": (0x00000100, "Massage wave"),
    "massage_timer_all_off": (0x00000200, "Massage timer / all off"),
}
LIGHT: Final = 0x00020000
# The rename editor accepts 14 UTF-16 units; the frame copies that many UTF-8 bytes.
RENAME_UNITS: Final = 14
LIGHT_LABEL: Final = "Under-bed light"
TIMER_LENGTH: Final = 16
TIMER_FLAGS_OFFSET: Final = 13
TIMER_BLOCKED_FLAG: Final = 0x20
TIMER_VALUE_OFFSET: Final = 14
TIMER_MINUTES: Final = {0xFF: 0, 0x01: 10, 0x02: 20, 0x03: 30}


def timer_minutes(data: bytes) -> int | None:
    """Decode a timer report from the qualified FFE4 characteristic."""
    if len(data) != TIMER_LENGTH or data[TIMER_FLAGS_OFFSET] & TIMER_BLOCKED_FLAG:
        return None
    return TIMER_MINUTES.get(data[TIMER_VALUE_OFFSET])
