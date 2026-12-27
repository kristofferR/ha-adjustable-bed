"""Moteck Bed Control 1.0.1 (iPhone): five remotes of one bed maker."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec import moteck_bed_control as codec
from ..codec.moteck_bed_control import Light, PositionAction, Step
from ..execution import STREAM_HOLD, ExecutionCapabilities

APP_LABEL: Final = "Moteck Bed Control"

# The app refreshes a held key every 100 ms, first one interval after the touch.
EXECUTION: Final[ExecutionCapabilities] = STREAM_HOLD
REFRESH_MS: Final = 100
STOP_FRAMES: Final = 3
SETUP_DELAY_MS: Final = 1000


@dataclass(frozen=True, slots=True)
class Motor:
    """The bits a key's upper button raises and lowers. The lower button swaps them."""

    raises: int
    lowers: int = 0

    def frame(self, *, up: bool, side: int) -> bytes:
        bits = (self.raises, self.lowers) if up else (self.lowers, self.raises)
        return codec.motor(*bits, side)


@dataclass(frozen=True, slots=True)
class Remote:
    label: str
    motors: Mapping[str, Motor]
    # Bed 1 and Bed 2 on one receiver. Their massage has no zones.
    two_sided: bool = False

    @property
    def sides(self) -> tuple[int, ...]:
        return (1, 2) if self.two_sided else (1,)


_HEAD: Final = Motor(0x01)
_LEGS: Final = Motor(0x02)
_BOTH: Final = Motor(0x03)
_MID_BODY: Final = Motor(0x04)
_SIMPLE: Final = {"head": _HEAD, "legs": _LEGS, "head_legs": _BOTH}

REMOTES: Final[dict[str, Remote]] = {
    "t1": Remote("Remote T1: head, legs and both, with L and R keys", _SIMPLE, two_sided=True),
    "t2": Remote("Remote T2: head, legs and both", _SIMPLE),
    "t3": Remote(
        "Remote T3: head, legs and MID BODY",
        {"head": _HEAD, "legs": _LEGS, "mid_body": _MID_BODY},
    ),
    # Bit 04 is the bed's foot end here, not the mid body.
    "t4": Remote(
        "Remote T4: head, legs, bed height and bed tilt",
        {"head": _HEAD, "legs": _LEGS, "bed_height": Motor(0x0C), "bed_tilt": Motor(0x08, 0x04)},
    ),
    "t5": Remote(
        "Remote T5: head, legs, MID BODY and bed tilt",
        {"head": _HEAD, "legs": _LEGS, "mid_body": _MID_BODY, "bed_tilt": Motor(0x08)},
    ),
}

# In the app's order. Memory 1 and 2 are the shared memory slots.
POSITIONS: Final = {
    "flat": 0, "zero_g": 1, "sleep": 2, "tv": 3, "memory_1": 4, "memory_2": 5,
}
POSITION_NAMES: Final = {
    "zero_g": "Zero gravity", "sleep": "Sleep", "tv": "TV",
    "memory_1": "Memory 1", "memory_2": "Memory 2",
}

MOTOR_FRAMES: Final = frozenset(
    motor.frame(up=up, side=side)
    for remote in REMOTES.values()
    for motor in remote.motors.values()
    for side in remote.sides
    for up in (True, False)
)
RECALL_FRAMES: Final = frozenset(
    codec.position(number, PositionAction.RECALL, side)
    for number in POSITIONS.values()
    for side in (1, 2)
)

# Each massage key as the step for the head and for the legs.
STEPS: Final = {
    "all_up": (Step.UP, Step.UP),
    "all_down": (Step.DOWN, Step.DOWN),
    "head_up": (Step.UP, Step.KEEP),
    "head_down": (Step.DOWN, Step.KEEP),
    "legs_up": (Step.KEEP, Step.UP),
    "legs_down": (Step.KEEP, Step.DOWN),
}
WAVES: Final = ("1", "2", "3")
MASSAGE_MINUTES: Final = (10, 20, 30)
# The first step waits this long after the frame that sets the time.
MASSAGE_TIME_GAP_MS: Final = 100

ROUTINE_MASSAGE: Final = ("none", "head", "legs", "head_and_legs", "wave", "off")
ROUTINE_LEVELS: Final = (1, 2, 3)
ROUTINE_LIGHT: Final = {"off": Light.OFF, "on": Light.ON, "toggle": Light.TRIGGER}


def routine(
    *,
    position: str | None = None,
    massage: str = "none",
    level: int = 1,
    minutes: int = 10,
    light: str = "off",
) -> bytes:
    """The one frame the app sends for a reminder."""
    zones = program = 0xFF
    if massage == "off":
        zones, program = 0x00, 0xF0
    elif massage != "none":
        time = minutes // 10 << 4
        if massage == "wave":
            program = time | level
        else:
            head = level if massage != "legs" else 0
            legs = level if massage != "head" else 0
            zones, program = legs << 4 | head, time | 0x0F
    return codec.routine(
        position=None if position is None else POSITIONS[position],
        zones=zones, program=program, light=ROUTINE_LIGHT[light],
    )
