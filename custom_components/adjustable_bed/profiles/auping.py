"""Auping Connect 2.4.4 with the Smart Base remote, the app's only Bluetooth remote."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec import auping as codec
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

NAME: Final = "AUPING_CM"
# The app writes a movement once and STOP on release, without a refresh or time limit.
EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)
# Home Assistant's own tap length: the app has only held buttons.
TAP_MS: Final = 1000
MEMORY_SLOTS: Final = 3

_MOTORS: Final = {1: ("back",), 2: ("back", "legs"), 3: ("head", "back", "legs")}
_DOUBLE: Final = 1
ALL: Final = "all_motors"
MOVEMENTS: Final = {
    f"{motor}_{direction}": codec.movement(None if motor == ALL else motor, up=direction == "up")
    for motor in (*codec.SECTIONS, ALL)
    for direction in ("up", "down")
}


@dataclass(frozen=True, slots=True)
class Layout:
    """The controls the app shows for one bed information read."""

    motors: tuple[str, ...]
    two_sided: bool

    @property
    def sides(self) -> tuple[codec.Side, ...]:
        """The sides a bed without its own side choice moves: both, or only the left drive."""
        return codec.SIDES if self.two_sided else ("left",)


def layout(bed_type: int, left_motors: int, right_motors: int) -> Layout:
    """The side with more motors decides the controls. All zeros is a full double bed."""
    if not (bed_type or left_motors or right_motors):
        return Layout(_MOTORS[3], two_sided=True)
    motors = max(count if count in (2, 3) else 1 for count in (left_motors, right_motors))
    return Layout(_MOTORS[motors], two_sided=bed_type == _DOUBLE)


def stored_layout(snapshot: object) -> Layout | None:
    """The layout of a saved bed information read, if it is complete."""
    if not isinstance(snapshot, Mapping):
        return None
    counts = [snapshot.get(key) for key in ("bed_type", "left_motors", "right_motors")]
    bed_type, left, right = counts
    if type(bed_type) is not int or type(left) is not int or type(right) is not int:
        return None
    return layout(bed_type, left, right)
