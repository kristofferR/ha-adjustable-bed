"""M-Motion Bed 1.0.1 (1), ``com.hdm.bedding.mmotion``.

The app sends the INNOVA Sleep System frame. The owner picks 1 to 4 motors from a
menu, which only decides the movement keys on screen: an opcode does the same on
every layout. A held key repeats one frame, so its counter does not move.
"""

from __future__ import annotations

from typing import Final

from .innova_sleep import BedType, Memory

REFRESH_MS: Final = 200
# One STOP, 200 ms after a key is released.
RELEASE_MS: Final = 200
# The app says "Memory saved" 3.2 s after SET and a position key are both down.
SAVE_FRAMES: Final = 17
# The alarm page reads the alarm, sets the clock 200 ms later, and reads the alarm
# back 100 ms after writing it.
ALARM_STEP_MS: Final = 200
ALARM_READ_MS: Final = 100

_BACK: Final = {"back": (0x1001, 0x1002)}
_FEET: Final = {"feet": (0x1003, 0x1004)}
_HEAD: Final = {"head_tilt": (0x1005, 0x1006)}


def _layout(label: str, motors: dict[str, tuple[int, int]]) -> BedType:
    return BedType(
        label,
        motors,
        # M1, M2 and M3, which the app labels "M3 / Lounger".
        memories=(
            Memory(0x1024, 0x9024, 5), Memory(0x1025, 0x9025, 6), Memory(0x1021, 0x9021, 2),
        ),
        presets={
            "zero_g": Memory(0x1020, 0x9020, 1),
            "tv": Memory(0x1022, 0x9022, 3),
            "anti_snore": Memory(0x1023, 0x9023, 4),
        },
        mode_control="massage_mode",
    )


LAYOUTS: Final[dict[str, BedType]] = {
    "1": _layout("1 motor: back", _BACK),
    "2": _layout("2 motors: back and feet", {**_BACK, "back_feet": (0x100B, 0x100C), **_FEET}),
    "3": _layout("3 motors: head, back and feet", {**_HEAD, **_BACK, **_FEET}),
    "4": _layout(
        "4 motors: head, back, waist and feet",
        {**_HEAD, **_BACK, "waist": (0x1007, 0x1008), **_FEET},
    ),
}
