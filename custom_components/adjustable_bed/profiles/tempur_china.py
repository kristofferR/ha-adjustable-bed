"""Direct Bluetooth controls from Tempur China 2.0.3 (9)."""

from typing import Final

from ..codec import keeson as codec
from ..execution import ExecutionCapabilities

NAME_FRAGMENT: Final = "BASE-I"
CLOCK_STARTUP_DELAY_S: Final = 0.3
FLAT_REPEAT_DELAY_S: Final = 120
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
    "tv": (0x00004000, "TV"),
    "spa": (0x40000000, "Spa"),
    "anti_snore": (0x00008000, "Anti-snore"),
}
MEMORY: Final = 0x00010000
MASSAGE_BUTTONS: Final = {
    "head_massage": (0x00000800, "Head massage"),
    "foot_massage": (0x00000400, "Foot massage"),
    "massage_timer": (0x00000200, "Massage timer"),
}
LIGHT: Final = 0x00020000


def matches_device_name(name: str | None) -> bool:
    """Mirror the Android device-name list filter, a shared candidate hint."""
    return name is not None and NAME_FRAGMENT in name.upper()


def release_frame() -> bytes:
    """Encode the seven-byte neutral emitted when a direction is released."""
    return codec.p2(0, "p2_padded")
