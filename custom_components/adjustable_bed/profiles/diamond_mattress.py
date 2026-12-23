"""Diamond Mattress ``com.diamondmattress.control`` 17: two layouts the user picks.

The app keeps the layout choice itself and never checks it against the base.
Every key is the classic ``6E 01 00 code sum8`` frame. Motors repeat while held
and releasing sends nothing: the app has no stop command.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from ..codec.richmat import TRANSPORTS
from ..execution import STREAM_HOLD
from .richmat import Button, RichmatProfile

NAME_PREFIX: Final = "QRRM"
"""Compared without case. Many other Richmat apps' receivers share it."""
REFRESH_MS: Final = 150
WRITE_UUID: Final = TRANSPORTS["w1"].write_uuid
"""The app looks this characteristic up in every service."""

AF_DM05: Final = "af_dm05"
AF_DM06: Final = "af_dm06"
LAYOUTS: Final = MappingProxyType(
    {
        AF_DM05: "AF-DM05, Massaging Base",
        AF_DM06: "AF-DM06, Zero Gravity (no massage)",
    }
)
# AF-DM06 recalls both memories but has no way to save them.
MEMORY_SAVE_LAYOUTS: Final = frozenset({AF_DM05})

_BASE: Final[dict[Button, int]] = {
    "head_up": 0x24,
    "head_down": 0x25,
    "feet_up": 0x26,
    "feet_down": 0x27,
    "flat": 0x31,
    "zero_g": 0x45,
    "anti_snore": 0x46,
    "tv": 0x58,
    "lounge": 0x59,
    "light_toggle": 0x3C,
}
_MASSAGE: Final[dict[Button, int]] = {
    "massage_head": 0x4C,
    "massage_foot": 0x4E,
    "massage_mode": 0x48,
}


def _profile(layout: str, codes: dict[Button, int]) -> RichmatProfile:
    return RichmatProfile(
        key=f"diamond_mattress_{layout}",
        execution=STREAM_HOLD,
        transports=("w1",),
        codes=MappingProxyType(codes),
        memory=((0x2E, 0x2B), (0x2F, 0x2C)),
        stop=None,
        motor_repeat_ms=REFRESH_MS,
        pace_from_write_start=True,
    )


PROFILES: Final = MappingProxyType(
    {
        AF_DM05: _profile(AF_DM05, {**_BASE, **_MASSAGE}),
        AF_DM06: _profile(AF_DM06, _BASE),
    }
)


def matches_name(name: str | None) -> bool:
    """The app's scan rule."""
    return (name or "")[: len(NAME_PREFIX)].upper() == NAME_PREFIX
