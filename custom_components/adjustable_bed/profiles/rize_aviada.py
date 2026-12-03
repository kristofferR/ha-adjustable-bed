"""Control frames from Rize Aviada 2.5 (6), the RIZE_LEG app."""

from typing import Final

from ..codec.okin_5a import ALTERNATE, STOP, WAKE, command, request
from ..execution import ExecutionCapabilities
from .okin_5a import Action, Okin5AProfile, Tap

LIFT_LONG_PRESS_MS: Final = 200
MASSAGE_LONG_PRESS_MS: Final = 500
MASSAGE_REFRESH_MS: Final = 200
MOTORS: Final = ("head", "feet", "legs")
LIFT: Final[dict[Action, int]] = {
    "head_up": 0x00,
    "head_down": 0x01,
    "feet_up": 0x02,
    "feet_down": 0x03,
    "legs_up": 0x04,
    "legs_down": 0x05,
}
MASSAGE_HOLDS: Final[dict[Action, int]] = {
    "massage_up_held": 0x60,
    "massage_down_held": 0x61,
}
HOLDS: Final = frozenset((*LIFT, *MASSAGE_HOLDS))
SAVE_PRESETS: Final[dict[Action, str]] = {
    "save_zero_g": "zero_g",
    "save_lounge": "lounge",
    "save_incline": "incline",
}
WAVES: Final[tuple[Action, ...]] = ("massage_wave_1", "massage_wave_2", "massage_wave_3")
MASSAGE_START: Final[tuple[Action, ...]] = ("massage_head_up", "massage_foot_up", "massage_wave_1")
MASSAGE_RELEASE: Final = command(0x6C)
SESSION_CLOSE: Final = request(0x0D)

_NORMAL: Final[dict[Action, int]] = {
    "flat": 0x10,
    "zero_g": 0x13,
    "anti_snore": 0x16,
    "lounge": 0x17,
    "incline": 0x18,
    "save_zero_g": 0x23,
    "save_lounge": 0x27,
    "save_incline": 0x28,
    "reset_lift_presets": 0x37,
    "massage_wave_1": 0x52,
    "massage_wave_2": 0x53,
    "massage_wave_3": 0x54,
    "massage_head_up": 0x60,
    "massage_foot_up": 0x62,
    "massage_off": 0x6F,
    "light_toggle": 0x70,
    "light_off": 0x74,
}
_ALTERNATE: Final[dict[Action, int]] = LIFT | MASSAGE_HOLDS | {
    "massage_up": 0x62,
    "massage_down": 0x63,
}
RIZE_AVIADA: Final = Okin5AProfile(
    key="rize_aviada",
    transport="nus",
    write_with_response=True,
    wake=(WAKE,),
    frames={"stop": STOP}
    | {action: command(key) for action, key in _NORMAL.items()}
    | {action: command(key, ALTERNATE) for action, key in _ALTERNATE.items()},
    recall=Tap(),
    hold_refresh_ms=MASSAGE_REFRESH_MS,
    # One lift start per hold. Use the shorter latched ceiling for all holds,
    # including the massage controls that refresh.
    execution=ExecutionCapabilities(hold="latched", hold_controls=HOLDS),
)
