"""INNOVA Sleep System 1.0.3 (3), ``com.innova.bedding.bt``.

The owner picks one of eight bed types. The type decides which keys the app
shows and what each opcode does: 1007 and 1008 move the lumbar support, the
whole frame or the right back, or are no motor at all.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities

EXECUTION: Final[ExecutionCapabilities] = STREAM_HOLD
REFRESH_MS: Final = 100
# STOP goes out 100 ms and again 200 ms after a key is released.
RELEASE_MS: Final = 100
STOP_REPEAT_MS: Final = 100
# A tap, shorter than one refresh.
TAP_MS: Final = 50
# The app recalls for as long as the key is held, and nothing reports arrival.
PRESET_PRESS_MS: Final = HOLD_CEILING_MS
# The settings key goes down first, then a memory key joins it. The app says
# "Memory Saved!" after 3.2 s with both down.
SETTINGS: Final = 0x8000
SETTINGS_FRAMES: Final = 2
SAVE_FRAMES: Final = 33
ALARM_STEP_MS: Final = 300

MASSAGE_WAVE: Final = 0x101C
# Named MASSAGE_TIMER in the app's code; the button reads ALL OFF.
MASSAGE_OFF: Final = 0x1011


@dataclass(frozen=True, slots=True)
class Control:
    """One held key, and how many STOP frames go out at each release time."""

    opcode: int
    stops: Literal[1, 2] = 2


@dataclass(frozen=True, slots=True)
class Memory:
    recall: int
    save: int
    alarm: int


@dataclass(frozen=True, slots=True)
class BedType:
    """The keys the app shows for one bed type."""

    label: str
    # Axis -> its up and down opcodes.
    motors: Mapping[str, tuple[int, int]]
    memories: tuple[Memory, ...]
    # The first zone sends the app's head opcodes, the second its foot opcodes.
    massage_zones: tuple[str, str] = ("head", "foot")
    # Keys whose effect the app never states, by entity key.
    extras: Mapping[str, tuple[str, int]] = field(default_factory=dict)

    def controls(self) -> dict[str, Control]:
        """Every key that can be held, by its Home Assistant name."""
        first, second = self.massage_zones
        return {
            **{
                f"{axis}_{way}": Control(opcode)
                for axis, pair in self.motors.items()
                for way, opcode in zip(("up", "down"), pair, strict=True)
            },
            "flat": Control(0x1026),
            **{
                f"memory_{slot}": Control(memory.recall, stops=1)
                for slot, memory in enumerate(self.memories, 1)
            },
            "light": Control(0x1030),
            f"massage_{first}_up": Control(0x1013, stops=1),
            f"massage_{first}_down": Control(0x1019, stops=1),
            f"massage_{second}_up": Control(0x1012, stops=1),
            f"massage_{second}_down": Control(0x1018, stops=1),
            "massage_wave": Control(MASSAGE_WAVE, stops=1),
            "massage_off": Control(MASSAGE_OFF, stops=1),
            **{name: Control(opcode) for name, (_, opcode) in self.extras.items()},
        }


_HEAD_TILT: Final = {"head_tilt": (0x1005, 0x1006)}
_BACK: Final = {"back": (0x1001, 0x1002)}
_LUMBAR: Final = {"lumbar": (0x1007, 0x1008)}
_FEET: Final = {"feet": (0x1003, 0x1004)}
_MEMORIES: Final = (
    Memory(0x1020, 0x9020, 1),
    Memory(0x1024, 0x9024, 5),
    Memory(0x1025, 0x9025, 6),
)

BED_TYPES: Final[dict[str, BedType]] = {
    "M5W": BedType(
        "M5W: back and feet, 4 memories",
        {**_BACK, **_FEET},
        (*_MEMORIES, Memory(0x1022, 0x9022, 3)),
    ),
    "M7W": BedType(
        "M7W: head tilt, back, lumbar and feet",
        {**_HEAD_TILT, **_BACK, **_LUMBAR, **_FEET},
        _MEMORIES,
    ),
    "M7V": BedType("M7V: back, lumbar and feet", {**_BACK, **_LUMBAR, **_FEET}, _MEMORIES),
    "M9W": BedType("M9W: back, lumbar and feet", {**_BACK, **_LUMBAR, **_FEET}, _MEMORIES),
    "M9P": BedType("M9P: head tilt, back and feet", {**_HEAD_TILT, **_BACK, **_FEET}, _MEMORIES),
    "M9I": BedType(
        "M9I: whole-bed tilt, back and feet",
        {"bed_tilt": (0x1007, 0x1008), **_BACK, **_FEET},
        _MEMORIES,
    ),
    "M9LR": BedType(
        "M9LR: left back, right back and shared feet",
        {"back_left": (0x1001, 0x1002), "back_right": (0x1007, 0x1008), **_FEET},
        _MEMORIES,
        massage_zones=("left", "right"),
    ),
    "M9RB": BedType(
        "M9RB: back and feet, with a + and - panel and 30 and 60 min keys",
        {**_BACK, **_FEET},
        _MEMORIES,
        # The app labels these only "+", "-", "30 min" and "60 min".
        extras={
            "extra_plus": ("Extra function plus", 0x1005),
            "extra_minus": ("Extra function minus", 0x1007),
            "extra_30_min": ("Extra function 30 min", 0x1006),
            "extra_60_min": ("Extra function 60 min", 0x1008),
        },
    ),
}
