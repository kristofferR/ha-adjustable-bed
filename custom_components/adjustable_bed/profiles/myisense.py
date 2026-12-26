"""myisense 5.0.3. The selected base layout controls addressing, never the word."""

from dataclasses import dataclass
from typing import Final

from ..execution import STREAM_HOLD
from .keeson import KeesonCommands as K
from .keeson import KeesonProfile, Release

BASE_NAMES: Final = ("base-i4", "base-i5")
LAYOUTS: Final = {
    "twin": "Twin",
    "queen": "Queen",
    "king": "King",
    "flex": "Flex (shared foot)",
    "split": "Split (independent sides)",
}
PAIRED: Final = frozenset({"flex", "split"})
# deviceCFG.bases, 2026-12-15, in first-match order. All use the built-in offsets.
STATUS_LAYOUTS: Final = ((19, True), (16, False), (23, True), (20, False))
INTERVAL_MS: Final = 150
RESET: Final = 0x08001000
ZERO: Final = 0
BASE: Final = KeesonProfile(
    key="myisense",
    execution=STREAM_HOLD,
    fixed_write=True,
    hold=(1, INTERVAL_MS),
    refresh_ms=INTERVAL_MS,
    preset_stop_ms=INTERVAL_MS,
    release=Release(steps=(), on_stop=False),
    presets={
        "flat": K.PRESET_FLAT,
        "zero_g": K.PRESET_ZERO_G,
        "tv": K.PRESET_TV,
        "anti_snore": K.PRESET_ANTI_SNORE,
    },
    tilt=False,
    lumbar=False,
    keeson_motor_names=False,
    massage="zone_steps",
)
WORDS: Final = {
    "Head up": K.MOTOR_HEAD_UP,
    "Head down": K.MOTOR_HEAD_DOWN,
    "Feet up": K.MOTOR_FEET_UP,
    "Feet down": K.MOTOR_FEET_DOWN,
    "Zero G": BASE.presets["zero_g"],
    "TV": BASE.presets["tv"],
    "Anti-snore shortcut": BASE.presets["anti_snore"],
    "Flat": BASE.presets["flat"],
    "Shortcut and timer reset": RESET,
    "Head massage up": K.MASSAGE_HEAD_UP,
    "Head massage down": K.MASSAGE_HEAD_DOWN,
    "Foot massage up": K.MASSAGE_FOOT_UP,
    "Foot massage down": K.MASSAGE_FOOT_DOWN,
    "Light": K.TOGGLE_SAFETY_LIGHTS,
    "Massage timer": K.MASSAGE_TIMER_STEP,
    "Status": ZERO,
}


@dataclass(frozen=True, slots=True)
class PumpProfile:
    minimum: int = 10
    maximum: int = 100
    first_poll: float = 0.5
    poll: float = 0.25
    begun_delay: float = 1
    adjustment_delay: float = 2
    slots: int = 3


PUMP: Final = PumpProfile()
DIS: Final = tuple(
    f"00002a{role}-0000-1000-8000-00805f9b34fb" for role in (24, 23, 25, 26, 27, 28, 29)
)
