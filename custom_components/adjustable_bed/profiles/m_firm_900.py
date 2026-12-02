"""The M-Firm 900 2.2 (16) app's Okin 5A controls."""

from typing import Final

from ..codec.okin_5a import ALTERNATE, STOP, WAKE, command
from ..const import BED_TYPE_M_FIRM_900
from ..execution import ExecutionCapabilities
from .okin_5a import Action, Okin5AProfile, Tap

_DIRECTIONS: Final[dict[Action, int]] = {
    "head_up": 0x00,
    "head_down": 0x01,
    "feet_up": 0x02,
    "feet_down": 0x03,
    "lumbar_up": 0x06,
    "lumbar_down": 0x07,
}
_LIMITS: Final[dict[Action, int]] = {
    "head_up_max": 0x00,
    "head_down_max": 0x01,
    "feet_up_max": 0x02,
    "feet_down_max": 0x03,
    "lumbar_up_max": 0x06,
    "lumbar_down_max": 0x07,
}
_MASSAGE_HOLDS: Final[dict[Action, int]] = {
    "massage_up_held": 0x62,
    "massage_down_held": 0x63,
}
_KEYS: Final[dict[Action, int]] = _DIRECTIONS | {
    "flat": 0x10,
    "zero_g": 0x13,
    "anti_snore": 0x16,
    "lounge": 0x17,
    "incline": 0x18,
    "save_zero_g": 0x23,
    "save_lounge": 0x27,
    "save_incline": 0x28,
    "massage_on": 0x51,
    "massage_off": 0x6F,
    "massage_wave_1": 0x52,
    "massage_wave_2": 0x53,
    "massage_wave_3": 0x54,
    "light_cycle": 0x70,
    "light_off": 0x74,
}
_ALTERNATE_KEYS: Final[dict[Action, int]] = _LIMITS | _MASSAGE_HOLDS | {
    "massage_up": 0x60,
    "massage_down": 0x61,
}
M_FIRM_900: Final = Okin5AProfile(
    key=BED_TYPE_M_FIRM_900,
    transport="nus",
    write_with_response=True,
    wake=(WAKE,),
    frames={"stop": STOP}
    | {action: command(key) for action, key in _KEYS.items()}
    | {action: command(key, ALTERNATE) for action, key in _ALTERNATE_KEYS.items()},
    recall=Tap(),
    hold_refresh_ms=200,
    execution=ExecutionCapabilities(
        hold="stream",
        hold_controls=frozenset((*_DIRECTIONS, *_MASSAGE_HOLDS)),
    ),
)
