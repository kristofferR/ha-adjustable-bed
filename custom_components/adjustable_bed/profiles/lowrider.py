"""Customatic LowRider 2.4 (7), one Bed Lift layout and one massage zone.

``Press`` and ``KeyRemote`` also describe the other apps on this codec.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec.lowrider import Key
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)
# Home Assistant supplies the up edge for a tap without a user release.
TAP_MS: Final = 500


@dataclass(frozen=True, slots=True)
class Press:
    """One key: its press, and every frame that lets it go. No release: a plain click."""

    press: int
    releases: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class KeyRemote:
    """An app whose every button is one ``Press``."""

    key: str
    axes: tuple[str, ...]
    controls: Mapping[str, Press]
    write_gap_ms: int = 0
    """The app's wait after each write, before the next frame."""
    card_holds: bool = False
    """The app holds every button from finger down to finger up."""


MOTIONS: Final = {
    "head_up": Press(Key.HEAD_UP, (Key.RELEASE_HEAD_UP,)),
    "head_down": Press(Key.HEAD_DOWN, (Key.RELEASE,)),
    "feet_up": Press(Key.FOOT_UP, (Key.RELEASE,)),
    "feet_down": Press(Key.FOOT_DOWN, (Key.RELEASE,)),
}
FLAT_GUARD_MS: Final = {
    Key.ANTI_SNORE: 6000,
    Key.ZERO_GRAVITY: 20000,
    Key.LOUNGE: 15000,
}
MASSAGE: Final = (Key.MASSAGE_OFF, Key.MASSAGE_LOW, Key.MASSAGE_MEDIUM, Key.MASSAGE_HIGH)
