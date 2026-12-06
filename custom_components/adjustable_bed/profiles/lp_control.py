"""LP Control 2.9.0 (``com.leggett.android.universal``) on its Richmat receiver.

LP Control drives three receivers. Gen2 and Okin have their own bed types; this
module holds the third, the Richmat receiver it finds by the ``FEE9`` service,
as a profile over ``codec/richmat.py``. Every command is the classic
``6E 01 00 code sum8`` key on the WiLinke ``d44bc439`` characteristic, the
transport of the L&P MlRM remote.

During setup the app asks which motors the base has, then whether it has
massage and an under-bed light; its four listed products are bundled layouts
of the same motors. Motors repeat every 200 ms while held, and releasing stops
the refresh without a release frame. A memory is saved by repeating its save
key 30 times at that interval.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from ..execution import STREAM_HOLD
from .richmat import Button, RichmatProfile

VARIANT: Final = "lp_control"
LABEL: Final = "LP Control app"
REFRESH_MS: Final = 200
SAVE_REPEATS: Final = 30

# The app's motor choices (``ArticulationViewModel``). Its products are bundled
# layouts: Prodigy PT and Symmetry SP have a pillow, head and foot, S-Cape HF a
# head and foot, and Bas-X HC and MFRM 51 a head.
MOTORS: Final = MappingProxyType(
    {
        "head": ("head",),
        "head_feet": ("head", "feet"),
        "pillow_head_feet": ("pillow", "head", "feet"),
        "head_lumbar_feet": ("head", "lumbar", "feet"),
        "pillow_head_lumbar_feet": ("pillow", "head", "lumbar", "feet"),
        "head1_head2_feet": ("head", "head_2", "feet"),
    }
)
MOTOR_CHOICES: Final = MappingProxyType(
    {
        "head": "Head (Bas-X HC, MFRM 51)",
        "head_feet": "Head and foot (S-Cape HF)",
        "pillow_head_feet": "Pillow, head and foot (Prodigy PT, Symmetry SP)",
        "head_lumbar_feet": "Head, lumbar and foot",
        "pillow_head_lumbar_feet": "Pillow, head, lumbar and foot",
        "head1_head2_feet": "Two heads and a foot",
    }
)
DEFAULT_MOTORS: Final = "pillow_head_feet"

# Each motor's raise and lower key, the low byte of ``0x6E0100xx``. Pillow and
# lumbar are the receiver's motors 1 and 2; the second head is its split head.
_MOTOR_KEYS: Final[dict[str, tuple[Button, Button, int, int]]] = {
    "head": ("head_up", "head_down", 0x24, 0x25),
    "feet": ("feet_up", "feet_down", 0x26, 0x27),
    "pillow": ("pillow_up", "pillow_down", 0x3F, 0x40),
    "lumbar": ("lumbar_up", "lumbar_down", 0x41, 0x42),
}
SECOND_HEAD_UP: Final = 0xD0
SECOND_HEAD_DOWN: Final = 0xD1
# The saved-positions page and the flat button.
_POSITIONS: Final[dict[Button, int]] = {"flat": 0x31, "zero_g": 0x45, "anti_snore": 0x46}
# The massage page: head and foot intensity, Wave and the off button.
_MASSAGE: Final[dict[Button, int]] = {
    "massage_head_up": 0x4C,
    "massage_head_down": 0x4D,
    "massage_foot_up": 0x4E,
    "massage_foot_down": 0x4F,
    "massage_wave": 0x39,
    "massage_off": 0x47,
}
LIGHT_TOGGLE: Final = 0x3C
MEMORY: Final = ((0x2E, 0x2B), (0x2F, 0x2C))


def motors(choice: str | None) -> tuple[str, ...]:
    """The motors of one choice; an unknown one keeps the app's default."""
    return MOTORS.get(choice or DEFAULT_MOTORS, MOTORS[DEFAULT_MOTORS])


def profile(choice: str | None, *, massage: bool, light: bool) -> RichmatProfile:
    """The Richmat profile for the motors and pages the user chose."""
    codes: dict[Button, int] = dict(_POSITIONS)
    for motor in motors(choice):
        if keys := _MOTOR_KEYS.get(motor):
            up, down, up_code, down_code = keys
            codes[up], codes[down] = up_code, down_code
    if massage:
        codes |= _MASSAGE
    if light:
        codes["light_toggle"] = LIGHT_TOGGLE
    return RichmatProfile(
        key=VARIANT,
        execution=STREAM_HOLD,
        transports=("w1",),
        codes=MappingProxyType(codes),
        memory=MEMORY,
        stop=None,
        motor_repeat_ms=REFRESH_MS,
        # The app schedules each write without waiting for its acknowledgement.
        pace_from_write_start=True,
    )
