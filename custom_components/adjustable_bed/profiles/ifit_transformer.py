"""iFit Transformer over Okin 5A.

Two Android packages share this profile: com.customatic.beddingworld.iFit 1.0 (4)
and the older com.rle.beddingworld.iFit 1.0 (2).
"""

from typing import Final

from ..codec.okin_5a import ALTERNATE, STOP, WAKE, command
from ..const import BED_TYPE_IFIT_TRANSFORMER
from ..execution import ExecutionCapabilities
from .okin_5a import Action, Okin5AProfile, Tap

_DIRECTIONS: Final[dict[Action, int]] = {
    "head_up": 0x00,
    "head_down": 0x01,
    "feet_up": 0x02,
    "feet_down": 0x03,
    "legs_up": 0x04,
    "legs_down": 0x05,
}
_MAX_ACTIONS: Final[dict[Action, int]] = {
    "head_up_max": 0x00,
    "head_down_max": 0x01,
    "feet_up_max": 0x02,
    "feet_down_max": 0x03,
    "legs_up_max": 0x04,
    "legs_down_max": 0x05,
}
# Holding a massage button sends another key than tapping it.
_MASSAGE_HOLDS: Final[dict[Action, int]] = {
    "massage_head_up_held": 0x66,
    "massage_head_down_held": 0x67,
    "massage_foot_up_held": 0x68,
    "massage_foot_down_held": 0x69,
}
_KEYS: Final[dict[Action, int]] = _DIRECTIONS | _MASSAGE_HOLDS | {
    "flat": 0x10,
    "zero_g": 0x13,
    "inverse": 0x14,
    "anti_snore": 0x16,
    "lounge": 0x17,
    "incline": 0x18,
    "stretch": 0x19,
    "save_zero_g": 0x23,
    "save_lounge": 0x27,
    "save_incline": 0x28,
    "massage_wave_1": 0x52,
    "massage_wave_2": 0x53,
    "massage_wave_3": 0x54,
    "massage_head_up": 0x60,
    "massage_head_down": 0x61,
    "massage_foot_up": 0x62,
    "massage_foot_down": 0x63,
    "massage_off": 0x6F,
    "light_toggle": 0x70,
    "light_on": 0x73,
    "light_off": 0x74,
}

IFIT_TRANSFORMER: Final = Okin5AProfile(
    key=BED_TYPE_IFIT_TRANSFORMER,
    transport="nus",
    write_with_response=True,
    wake=(WAKE,),
    frames={"stop": STOP}
    | {action: command(key) for action, key in _KEYS.items()}
    | {action: command(key, ALTERNATE) for action, key in _MAX_ACTIONS.items()},
    recall=Tap(),
    hold_refresh_ms=200,
    execution=ExecutionCapabilities(
        hold="stream",
        hold_controls=frozenset((*_DIRECTIONS, *_MASSAGE_HOLDS)),
    ),
)
