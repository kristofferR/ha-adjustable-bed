"""Customatic LowRider 2.4 (7), one Bed Lift layout and one massage zone."""

from dataclasses import dataclass
from typing import Final

from ..codec.lowrider import Key
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)
# Home Assistant supplies the up edge for a tap without a user release.
TAP_MS: Final = 500


@dataclass(frozen=True, slots=True)
class Motion:
    press: Key
    release: Key


MOTIONS: Final = {
    "head_up": Motion(Key.HEAD_UP, Key.RELEASE_HEAD_UP),
    "head_down": Motion(Key.HEAD_DOWN, Key.RELEASE),
    "feet_up": Motion(Key.FOOT_UP, Key.RELEASE),
    "feet_down": Motion(Key.FOOT_DOWN, Key.RELEASE),
}
FLAT_GUARD_MS: Final = {
    Key.ANTI_SNORE: 6000,
    Key.ZERO_GRAVITY: 20000,
    Key.LOUNGE: 15000,
}
MASSAGE: Final = (Key.MASSAGE_OFF, Key.MASSAGE_LOW, Key.MASSAGE_MEDIUM, Key.MASSAGE_HIGH)
