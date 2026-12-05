"""Commands and timing for the explicit Hugel Motion Plus route."""

from enum import IntEnum
from typing import Final

from ..codec import keeson
from ..execution import ExecutionCapabilities

REFRESH_MS: Final = 300
RELEASE_MS: Final = 100
PRESS_MS: Final = 450
MAX_HOLD_MS: Final = 5_000
MEMORY_SAVE_MS: Final = 5_200
CONFIRMATION_COUNT: Final = 5
CONFIRMATION_INTERVAL_S: Final = 1.0
CONFIRMATION: Final = keeson.checked(b"\xe1\x80\x05")


class Action(IntEnum):
    """Keys reached by the ordinary Plus controls."""

    BACK_UP = 0x00000001
    BACK_DOWN = 0x00000002
    LEGS_UP = 0x00000004
    LEGS_DOWN = 0x00000008
    NECK_UP = 0x00000010
    NECK_DOWN = 0x00000020
    RELEASE = 0x00000000
    FLAT = 0x08000000
    ANTI_SNORE = 0x00008000
    ZERO_GRAVITY = 0x00001000
    UNDER_BED_LIGHT = 0x00020000
    MEMORY_A = 0x00002000
    MEMORY_B = 0x00004000
    MEMORY_C = 0x00010000
    MEMORY_D = 0x00040000
    MASSAGE_HEAD_UP = 0x00000800
    MASSAGE_HEAD_DOWN = 0x00800000
    MASSAGE_WAVE_UP = 0x10000000
    MASSAGE_WAVE_DOWN = 0x04000000
    MASSAGE_TOGGLE = 0x00000100
    MASSAGE_OFF = 0x02000000
    MASSAGE_TIMER = 0x00000200


MEMORY: Final = (Action.MEMORY_A, Action.MEMORY_B, Action.MEMORY_C, Action.MEMORY_D)
HOLD_CONTROLS: Final = {
    "back_up": Action.BACK_UP,
    "back_down": Action.BACK_DOWN,
    "legs_up": Action.LEGS_UP,
    "legs_down": Action.LEGS_DOWN,
    "neck_up": Action.NECK_UP,
    "neck_down": Action.NECK_DOWN,
}
EXECUTION: Final = ExecutionCapabilities(
    hold="stream", hold_controls=frozenset(HOLD_CONTROLS), max_hold_ms=MAX_HOLD_MS,
)


def encode(action: Action) -> bytes:
    """Encode the single-receiver layout using the common E6 codec."""
    return keeson.frame(action, header=0xE6, order="little", side=0)
