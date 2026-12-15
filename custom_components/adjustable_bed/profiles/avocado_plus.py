"""Avocado Adjustable Base 1.0.2, Plus (P4RN). Base only opens support."""

from typing import Final

from ..execution import STREAM_HOLD
from .richmat import Button, RichmatProfile

SCAN_TERMS: Final = ("QRRM", "COOL", "MPE_", "209A", "BED-")
STARTUP: Final = (
    ("deviceFunctionItemExitLimit", 0),
    ("deviceFunctionItemCheckClock", 1),
    ("deviceFunctionItemCheckLight", 1),
    ("deviceFunctionItemCheckMusic", 1),
)
MENU_DELAY_S: Final = 1.0
RESIDUAL_EXPIRY_S: Final = 0.5
ALARM_REFRESH_S: Final = 0.2
LONG_PRESS_S: Final = 3.0
# Flat and the three timers have no long code. The app sends zero at the threshold.
LONG_CODE: Final = 0
TIMERS: Final = {10: 0x5F, 20: 0x63, 30: 0x61}
PRESETS: Final[dict[Button, tuple[int, int]]] = {
    "tv": (0x58, 0x64),
    "anti_snore": (0x46, 0x69),
    "zero_g": (0x45, 0x66),
    "lounge": (0x59, 0x65),
}
MEMORY: Final = ((0x2E, 0x2B), (0x2F, 0x2C))
WAKE_ACTIONS: Final[dict[str, int]] = {
    **{key: codes[0] for key, codes in PRESETS.items()},
    **{f"memory_{i}": codes[0] for i, codes in enumerate(MEMORY, 1)},
}
MOTORS: Final[dict[str, tuple[Button, Button]]] = {
    "back": ("head_up", "head_down"),
    "legs": ("feet_up", "feet_down"),
    "lumbar": ("lumbar_up", "lumbar_down"),
}
PROFILE: Final = RichmatProfile(
    key="avocado_plus",
    transports=("n1", "w1", "w2", "w3", "w4", "w5"),
    execution=STREAM_HOLD,
    motor_repeat_ms=100,
    stop=0x6E,
    memory=MEMORY,
    codes={
        "head_up": 0x24,
        "head_down": 0x25,
        "feet_up": 0x26,
        "feet_down": 0x27,
        "lumbar_up": 0x3F,
        "lumbar_down": 0x40,
        "light_toggle": 0x3C,
        "flat": 0x31,
        "massage_head_up": 0x4C,
        "massage_foot_up": 0x4E,
        "massage_mode": 0x48,
        "massage_off": 0x5E,
        "sleep_aid": 0x86,
        **{name: codes[0] for name, codes in PRESETS.items()},
    },
)
LABELS: Final = {
    "tv": "TV",
    "anti_snore": "anti-snoring",
    "zero_g": "zero gravity",
    "lounge": "lounge",
}
LONG_KEYS: Final = {
    "flat": "Long press flat",
    **{str(minutes): f"Long press {minutes} minute massage" for minutes in TIMERS},
}
