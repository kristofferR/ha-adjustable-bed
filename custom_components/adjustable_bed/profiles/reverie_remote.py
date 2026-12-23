"""Reverie Remote 1.2, Serta Motion Signature 1.8 and America's Sleep Specialists 1.3."""

from dataclasses import dataclass
from typing import Final

from ..codec.reverie import MAX_LIGHT_TIMEOUT
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities


@dataclass(frozen=True, slots=True)
class RemoteProfile:
    label: str
    target_unit: str | None
    initial_light_timer: str | None
    # Home Assistant tap and hold bounds. Android supplies the gesture callbacks.
    tap_ms: int = 250
    execution: ExecutionCapabilities = ExecutionCapabilities(
        hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS
    )


REVERIE: Final = RemoteProfile("Reverie Remote app", target_unit="%", initial_light_timer=None)
# America's Sleep Specialists 1.3 is the same app under another brand.
SERTA: Final = RemoteProfile(
    "Serta Motion Signature Remote and America's Sleep Specialists apps",
    target_unit=None,
    initial_light_timer="Off",
)
SERTA_MASSAGE_TO_LIFT_SECONDS: Final = 2
SERTA_HEAD_TO_FOOT_SECONDS: Final = 30
SERTA_AUTO_OFF_MAX_SECONDS: Final = 23 * 60 + 59

NAME: Final = "Reverie"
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
