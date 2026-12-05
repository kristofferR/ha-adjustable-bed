"""Luxury 2.0 Remote, Softide BLE H and Softide BLE M keys and selectors."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from ..const import (
    BED_TYPE_LUXURY_REMOTE,
    BED_TYPE_SOFTIDE_BLE_H,
    BED_TYPE_SOFTIDE_BLE_M,
    CONF_SOFTIDE_BED_SIDE,
)
from ..execution import STREAM_HOLD

type Zone = Literal["head", "foot"]

SIDE_LABELS: Final = {"left": "Left", "right": "Right", "both": "Both"}
SIDES: Final = {"left": 1, "right": 2, "both": 3}
EXECUTION: Final = STREAM_HOLD
MOVEMENT: Final = {"back_up": 0x07, "back_down": 0x10, "legs_up": 0x09, "legs_down": 0x12}
EXTRA_MOVEMENT: Final = {"tilt_up": 0x71, "tilt_down": 0x72, "lumbar_up": 0x73, "lumbar_down": 0x74}
PRESETS: Final = {"flat": 0x08, "zero_g": 0x11, "tv": 0x04, "lounge": 0x06}
LIGHT: Final = {True: 0x75, False: 0x76}
TIMER: Final = {0: 0x18, 10: 0x13, 20: 0x14, 30: 0x15}
MASSAGE: Final[Mapping[Zone, tuple[int, ...]]] = {
    "head": (0x29, 0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F),
    "foot": (0x28, 0x20, 0x21, 0x5F, 0x60, 0x24, 0x25, 0x63),
}


@dataclass(frozen=True, slots=True)
class Profile:
    label: str
    version: str
    refresh_ms: int
    movement: Mapping[str, int]
    side_selectable: bool = False
    rename: bool = False

    def side(self, data: Mapping[str, object]) -> int:
        wanted = data.get(CONF_SOFTIDE_BED_SIDE)
        if self.side_selectable and isinstance(wanted, str):
            return SIDES.get(wanted, 1)
        # Luxury's title-case labels never match the builder's uppercase selectors.
        return 1


PROFILES: Final = {
    BED_TYPE_LUXURY_REMOTE: Profile(
        "Luxury 2.0 Remote",
        "1.0",
        190,
        {**MOVEMENT, **EXTRA_MOVEMENT},
    ),
    BED_TYPE_SOFTIDE_BLE_H: Profile(
        "Softide BLE H",
        "1.4",
        190,
        {**MOVEMENT, **EXTRA_MOVEMENT},
        side_selectable=True,
        rename=True,
    ),
    BED_TYPE_SOFTIDE_BLE_M: Profile(
        "Softide BLE M",
        "1.3",
        190,
        MOVEMENT,
        side_selectable=True,
        rename=True,
    ),
}
