"""iFLEX Remote 1.1.1.022 (111022), com.reidea.kingtronic.

Every button writes its code once when touched and its code + C0 twice when let
go. One worker sends the frames and waits 500 ms after each, so a release never
follows its press sooner than that.
"""

from typing import Final

from ..const import BED_TYPE_KINGTRONIC
from .lowrider import KeyRemote, Press

SCAN_SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
NAME_FRAGMENT: Final = "RLBLE:"
CONTROL_SERVICE: Final = "0000ff02-0000-1000-8000-00805f9b34fb"
# The app takes both roles from their position in the service, never by UUID.
NOTIFY_INDEX: Final = 0
WRITE_INDEX: Final = 1

_CODES: Final = {
    "head_up": 0x01,
    "head_down": 0x02,
    "feet_up": 0x03,
    "feet_down": 0x04,
    "flat": 0x05,
    "light": 0x06,
    "incline": 0x07,
    "zero_g": 0x08,
    "lounge": 0x09,
    "massage_head_up": 0x0A,
    "massage_head_down": 0x0B,
    "massage_foot_up": 0x0C,
    "massage_foot_down": 0x0D,
    "massage_off": 0x0E,
    "massage_full_body": 0x0F,
    "massage_wave_1": 0x11,
    "massage_wave_2": 0x12,
    "massage_wave_3": 0x13,
    "waist_up": 0x14,
    "waist_down": 0x15,
}
KINGTRONIC: Final = KeyRemote(
    key=BED_TYPE_KINGTRONIC,
    axes=("head", "feet", "waist"),
    controls={name: Press(code, (code | 0xC0,) * 2) for name, code in _CODES.items()},
    write_gap_ms=500,
    card_holds=True,
)
