"""The Rize Contempo III 3.1 (9) app's Okin 5A controls."""

from typing import Final

from ..codec.okin_5a import ALTERNATE, STOP, WAKE, command, request
from ..execution import ExecutionCapabilities
from .okin_5a import Action, Okin5AProfile, Tap

NAME_FRAGMENT: Final = "iFlex"
REFRESH_MS: Final = 200
MOTORS: Final = ("head", "feet", "lumbar")
DIRECTIONS: Final[dict[Action, int]] = {
    "head_up": 0x00,
    "head_down": 0x01,
    "feet_up": 0x02,
    "feet_down": 0x03,
    "lumbar_up": 0x06,
    "lumbar_down": 0x07,
}
MAX_ACTIONS: Final[dict[Action, int]] = {
    "head_up_max": 0x00,
    "head_down_max": 0x01,
    "feet_up_max": 0x02,
    "feet_down_max": 0x03,
    "lumbar_up_max": 0x06,
    "lumbar_down_max": 0x07,
}
SAVE_PRESETS: Final[dict[Action, str]] = {
    "save_zero_g": "zero_g",
    "save_incline": "incline",
    "save_lounge": "lounge",
}
WAVES: Final[tuple[Action, ...]] = ("massage_wave_1", "massage_wave_2", "massage_wave_3")
_MASSAGE_HOLDS: Final[dict[Action, int]] = {"massage_up_held": 0x62, "massage_down_held": 0x63}
HOLDS: Final = frozenset((*DIRECTIONS, *_MASSAGE_HOLDS))

_KEYS: Final[dict[Action, int]] = DIRECTIONS | {
    "flat": 0x10,
    "anti_snore": 0x16,
    "lounge": 0x17,
    "zero_g": 0x13,
    "incline": 0x18,
    "save_zero_g": 0x23,
    "save_incline": 0x28,
    "save_lounge": 0x27,
    "massage_off": 0x6F,
    "massage_wave_1": 0x52,
    "massage_wave_2": 0x53,
    "massage_wave_3": 0x54,
    "light_toggle": 0x70,
    "light_off": 0x74,
}
_ALTERNATE_KEYS: Final[dict[Action, int]] = (
    MAX_ACTIONS
    | _MASSAGE_HOLDS
    | {
        "massage_up": 0x60,
        "massage_down": 0x61,
    }
)
RIZE_CONTEMPO_III: Final = Okin5AProfile(
    key="rize_contempo_iii",
    transport="nus",
    # Prefer a response when the current RX supports one. The app leaves the
    # effective ATT mode to Android and the characteristic.
    write_with_response=True,
    wake=(WAKE,),
    frames={"stop": STOP}
    | {action: command(key) for action, key in _KEYS.items()}
    | {action: command(key, ALTERNATE) for action, key in _ALTERNATE_KEYS.items()},
    recall=Tap(),
    hold_refresh_ms=REFRESH_MS,
    execution=ExecutionCapabilities(hold="stream", hold_controls=HOLDS),
)
TEARDOWN: Final = request(0x0D)
