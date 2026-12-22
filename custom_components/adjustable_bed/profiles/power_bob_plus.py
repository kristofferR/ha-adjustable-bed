"""Power Bob Plus App 2.1 (3), customatic.com.customaticv11, shown as Bob Remote."""

from typing import Final

from ..const import BED_TYPE_POWER_BOB_PLUS
from .lowrider import KeyRemote, Press

_HEAD_UP_STOP: Final = 0xC1
_STOP: Final = 0xC2
# After a massage plus or minus, the app's next massage click sends these two
# frames instead of its own. Home Assistant sends them when the press ends, so
# no later command is swallowed.
_MASSAGE_STOP: Final = (_HEAD_UP_STOP, _STOP)

POWER_BOB_PLUS: Final = KeyRemote(
    key=BED_TYPE_POWER_BOB_PLUS,
    axes=("head", "feet"),
    controls={
        "head_up": Press(0x01, (_HEAD_UP_STOP,)),
        "head_down": Press(0x02, (_STOP,)),
        "feet_up": Press(0x03, (_STOP,)),
        "feet_down": Press(0x04, (_STOP,)),
        "flat": Press(0x05),
        "incline": Press(0x07),
        "zero_g": Press(0x08),
        "massage_head_up": Press(0x0A, _MASSAGE_STOP),
        "massage_head_down": Press(0x0B, _MASSAGE_STOP),
        "massage_foot_up": Press(0x0C, _MASSAGE_STOP),
        "massage_foot_down": Press(0x0D, _MASSAGE_STOP),
        "massage_off": Press(0x0E),
        "massage_full_body": Press(0x0F),
        "massage_wave_1": Press(0x11),
        "massage_wave_2": Press(0x12),
        "massage_wave_3": Press(0x13),
    },
)
