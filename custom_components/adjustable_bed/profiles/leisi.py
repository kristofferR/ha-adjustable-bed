"""蕾丝智慧睡眠V8 1.0 (com.leisi): four pages of one app, with three sets of controls.

The app picks a page from the serial number, which is also the Bluetooth name.
A serial it does not know opens the page without lumbar or sides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from ..codec import leisi as codec
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

APP_LABEL: Final = "蕾丝智慧睡眠V8 (Leisi)"
SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"

type Side = Literal["left", "right"]
SIDES: Final[tuple[Side, Side]] = ("left", "right")
SELECT_SIDE: Final = {"both": 0xF9, "left": 0xFA, "right": 0xFB}

# The app writes a movement once and STOP on release, without a refresh or time limit.
EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)
# Home Assistant's own tap length: the app has only held buttons.
TAP_MS: Final = 1000


@dataclass(frozen=True, slots=True)
class Layout:
    """The controls of one page."""

    label: str
    motors: tuple[str, ...] = ("back", "legs")
    two_sided: bool = False


LAYOUTS: Final = {
    "standard": Layout("Back and legs (EC204…01 and other serial numbers)"),
    "lumbar": Layout("Back, legs and lumbar (EC205…01)", ("back", "legs", "lumbar")),
    "sides": Layout("Back and legs, left and right side (EC205…02)", two_sided=True),
}

# The app compares characters 1 to 5, 9 and 10. The three between them are free.
NAMES: Final = {"EC204*01": "standard", "EC205*01": "lumbar", "EC205*02": "sides"}
_NAMES: Final = tuple(
    (re.compile(pattern.replace("*", ".{3}"), re.DOTALL), layout)
    for pattern, layout in NAMES.items()
)

# For shared reports: the characters that pick the page, and the ones that name one person's bed.
# Entity ids hold it in lower case, where only the known models are safe from matching a payload.
SERIAL: Final = re.compile(r"(?<![0-9A-Za-z])(EC\d{3}|ec20\d)[^\s]{3}(\d\d)[0-9A-Za-z]*")


def layout_from_name(name: object) -> str | None:
    """The page the app opens for a serial number it knows."""
    if not isinstance(name, str):
        return None
    return next((layout for pattern, layout in _NAMES if pattern.match(name)), None)


MOVEMENTS: Final = {
    f"{motor}_{direction}": codec.control(opcode + (direction == "down"))
    for motor, opcode in (("back", 0xA0), ("legs", 0xA2), ("lumbar", 0xA4))
    for direction in ("up", "down")
}

FLAT: Final = 0xB9
ZERO_GRAVITY: Final = 0xB2
ANTI_SNORE: Final = 0xB8


@dataclass(frozen=True, slots=True)
class Preset:
    key: str
    label: str
    app_label: str
    opcode: int


# In the app's order. Flat, zero gravity and anti-snore are the shared presets.
PRESETS: Final = (
    Preset("sleep", "Sleep", "一键助眠", 0xC3),
    Preset("cradle", "Cradle", "哄睡模式", 0xC0),
    Preset("waist", "Waist and abdomen", "腰腹舒缓", 0xC4),
    Preset("face_mask", "Face mask", "女王面膜", 0xC5),
    Preset("meditation", "Meditation", "冥想放松", 0xBC),
    Preset("deep_sleep", "Deep sleep", "深睡模式", 0xBD),
    Preset("after_drinking", "After drinking", "酒后呵护", 0x02),
    Preset("yoga", "Yoga", "瑜伽模式", 0xB5),
    Preset("knees", "Knee rest", "护膝模式", 0xBE),
    Preset("immersive", "Immersive viewing", "沉浸视听", 0x01),
    Preset("pregnancy", "Pregnancy", "孕期呵护", 0xBA),
    Preset("light_reading", "Light reading", "轻度阅读", 0x03),
    Preset("after_surgery", "After surgery", "术后恢复", 0x04),
    Preset("gaming", "Gaming", "游戏娱乐", 0xB7),
    Preset("movie", "Movie", "观影模式", 0xB0),
    Preset("nursing", "Nursing", "哺乳模式", 0xB3),
    Preset("long_reading", "Long reading", "长时阅读", 0x05),
    Preset("work", "Study and work", "学习办公", 0x06),
)

# Off, then levels 1 to 3. Each zone has its own off key.
MASSAGE: Final = {"back": (0xE8, 0xC7, 0xC8, 0xC9), "legs": (0xE9, 0xCA, 0xCB, 0xCC)}
LIGHT: Final = {True: 0xFE, False: 0xFC}

# What each saved time does, by its ``set_alarm`` wake action.
TIMERS: Final = {"wake_up": codec.WAKE, "flat": codec.SLEEP}
SNORE_SENSITIVITY: Final = {"low": 0, "medium": 1, "high": 2}
