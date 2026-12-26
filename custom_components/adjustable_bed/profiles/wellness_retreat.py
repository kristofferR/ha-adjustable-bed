"""Wellness Retreat 1.0.5 side selectors, layouts and handset keys."""

from typing import Final

from ..codec import sleep_assistant as codec
from ..execution import STREAM_HOLD

LAYOUTS: Final = {
    "relax": "Relax",
    "renew": "Renew",
    "restore": "Restore",
    "rewind": "Rewind",
}
SIDES: Final = {"both": 0, "side_a": 1, "side_b": 2}
EXECUTION: Final = STREAM_HOLD
REFRESH_MS: Final = 200
RELEASE_MS: Final = 200
TIMER_MS: Final = 300
COLOUR_DELAY: Final = 0.2
MAX_COLOUR: Final = 210
COMMANDS: Final = {
    "stop": 0,
    "head_up": 0x01,
    "head_down": 0x02,
    "feet_up": 0x04,
    "feet_down": 0x08,
    "tilt_up": 0x50,
    "tilt_down": 0xA0,
    "flat": 0x08000000,
    "zero_g": 0x1000,
    "reading": 0x2000,
    "tv": 0x4000,
    "anti_snore": 0x8000,
    "demo": 0x40000000,
    "head_massage": 0x0800,
    "foot_massage": 0x0400,
    "massage_mode": 0x04000000,
    "music": 0x00010000,
    "light_toggle": 0x00020000,
    "massage_timer": 0x0200,
}
LIMITED_COMMANDS: Final = {
    "tilt_up": ("renew",),
    "tilt_down": ("renew",),
    "tv": ("renew", "restore", "rewind"),
    "anti_snore": ("relax", "renew"),
    "massage_mode": ("renew", "rewind"),
    "music": ("renew",),
    "massage_timer": ("relax", "restore"),
}
# What the remote's picture calls these positions. The app's code has other names for
# them, which only Restore's pictures of a television and a book bear out. Renew's
# position I is ``music``.
POSITIONS: Final = {
    "relax": {"reading": "M"},
    "renew": {"reading": "II", "tv": "III"},
    "restore": {},
    "rewind": {"reading": "I", "tv": "II"},
}


def frame(key: int, side: int) -> bytes:
    if key in (COMMANDS["reading"], COMMANDS["tv"]):
        key |= 0x08000000
    return codec.aa_key(key, side=side)
