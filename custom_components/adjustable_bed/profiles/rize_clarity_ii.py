"""Direct BLE controls from Rize Clarity II 2.2 for the Okin 5A format."""

from typing import Final

from ..codec.okin_5a import ALTERNATE, STOP, WAKE, command
from ..execution import ExecutionCapabilities
from .okin_5a import Action, Okin5AProfile, Tap

_DIRECTIONS: Final[dict[Action, int]] = {
    "head_up": 0x00,
    "head_down": 0x01,
    "feet_up": 0x02,
    "feet_down": 0x03,
}
_MAX_ACTIONS: Final[dict[Action, int]] = {
    "head_up_max": 0x00,
    "head_down_max": 0x01,
    "feet_up_max": 0x02,
    "feet_down_max": 0x03,
}
_MASSAGE_HOLDS: Final[dict[Action, int]] = {
    "massage_up_held": 0x66,
    "massage_down_held": 0x67,
}
_KEYS: Final[dict[Action, int]] = _DIRECTIONS | _MASSAGE_HOLDS | {
    "flat": 0x10,
    "zero_g": 0x13,
    "anti_snore": 0x16,
    "lounge": 0x17,
    "incline": 0x18,
    "save_zero_g": 0x23,
    "save_incline": 0x28,
    "save_lounge": 0x27,
    "massage_up": 0x60,
    "massage_down": 0x61,
    "massage_off": 0x6F,
    "massage_wave_1": 0x52,
    "massage_wave_2": 0x53,
    "massage_wave_3": 0x54,
    "light_toggle": 0x70,
    "light_off": 0x74,
}

RIZE_CLARITY_II: Final = Okin5AProfile(
    key="rize_clarity_ii",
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
