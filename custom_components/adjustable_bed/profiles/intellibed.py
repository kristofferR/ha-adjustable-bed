"""Intellibed Sleep Genius 2.1.67 OLD and HHC routes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from ..codec import keeson, motomotion
from ..execution import STREAM_HOLD, ExecutionCapabilities

CHOICES: Final = {"old": "Old / white remote", "hhc": "HHC / silver remote"}
COLOR_OFFSETS_MS: Final = (300, 400, 500, 600)
MOVE_INTERVAL_MS: Final = 100
HHC_TIMER_INCREMENT: Final = bytes.fromhex("00 02 00 00")
HHC_TIMER_FINISH_MS: Final = 100


def uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


@dataclass(frozen=True, slots=True)
class Action:
    label: str
    command: int
    parameter: int = 0
    delay_ms: int = 0
    light: bool = False


@dataclass(frozen=True, slots=True)
class Color:
    label: str
    components: tuple[int, int, int]

    def frames(self) -> tuple[bytes, ...]:
        return tuple(
            motomotion.binary_command(command, value)
            for command, value in zip((0x80E8, 0x80E9, 0x80EA), self.components, strict=True)
        )


@dataclass(frozen=True, slots=True)
class Profile:
    key: Literal["old", "hhc"]
    write_service: str
    write_uuid: str
    notify_service: str
    notify_uuid: str
    actions: Mapping[str, Action]
    movements: Mapping[str, Action]
    presets: Mapping[str, Action]
    execution: ExecutionCapabilities = STREAM_HOLD
    # The screen dispatches only FFE4, even when HHC subscribes to FFE1.
    ui_notify_uuid: str = uuid("ffe4")
    colors: Mapping[str, Color] = field(default_factory=dict)
    timers: Mapping[int, Action] = field(default_factory=dict)

    def encode(self, action: Action) -> bytes:
        if self.key == "old":
            return keeson.frame(action.command)
        return motomotion.binary_command(action.command, action.parameter)


PROFILES: Final[dict[str, Profile]] = {
    "old": Profile(
        "old",
        uuid("ffe5"),
        uuid("ffe9"),
        uuid("ffe0"),
        uuid("ffe4"),
        {
            "head_up": Action("Increase head massage", 0x800, 0, 0, False),
            "head_down": Action("Decrease head massage", 0x800000, 0, 0, False),
            "feet_up": Action("Increase feet massage", 0x400, 0, 0, False),
            "feet_down": Action("Decrease feet massage", 0x1000000, 0, 0, False),
            "massage_off": Action("Stop all massage", 0x2000000, 0, 0, False),
            "timer_cycle": Action("Increase massage timer", 0x200, 0, 0, False),
            "light_toggle": Action("Light toggle", 0x20000, 0, 100, True),
        },
        movements={
            "back_up": Action("Raise back", 0x01),
            "back_down": Action("Lower back", 0x02),
            "legs_up": Action("Raise legs", 0x04),
            "legs_down": Action("Lower legs", 0x08),
        },
        presets={
            "flat": Action("Flat", 0x08000000),
            "tv": Action("TV", 0x1000),
            "zero_g": Action("Zero gravity", 0x4000),
            "lounge": Action("Lounge", 0x2000),
        },
    ),
    "hhc": Profile(
        "hhc",
        uuid("ffe0"),
        uuid("ffe1"),
        uuid("ffe0"),
        uuid("ffe1"),
        {
            "head_up": Action("Increase head massage", 0x8102, 0, 0, False),
            "head_down": Action("Decrease head massage", 0x8104, 0, 0, False),
            "feet_up": Action("Increase feet massage", 0x8103, 0, 0, False),
            "feet_down": Action("Decrease feet massage", 0x8105, 0, 0, False),
            "massage_off": Action("Stop all massage", 0x8100, 0, 0, False),
            "head_off": Action("Head massage off", 0x8279, 0, 100, False),
            "head_low": Action("Head massage low", 0x8279, 40, 100, False),
            "head_medium": Action("Head massage medium", 0x8279, 80, 100, False),
            "head_high": Action("Head massage high", 0x8279, 120, 100, False),
            "feet_off": Action("Feet massage off", 0x827A, 0, 100, False),
            "feet_low": Action("Feet massage low", 0x827A, 40, 100, False),
            "feet_medium": Action("Feet massage medium", 0x827A, 80, 100, False),
            "feet_high": Action("Feet massage high", 0x827A, 120, 100, False),
            "light_on": Action("White light on", 0x80F1, 0, 100, True),
            "light_off": Action("White light off", 0x80F2, 0, 100, True),
        },
        movements={
            "back_up": Action("Raise back", 0x02),
            "back_down": Action("Lower back", 0x01),
            "legs_up": Action("Raise legs", 0x08),
            "legs_down": Action("Lower legs", 0x04),
        },
        presets={
            "flat": Action("Flat", 0x5555),
            "tv": Action("TV", 0x800A),
            "zero_g": Action("Zero gravity", 0x800B),
            "lounge": Action("Lounge", 0x800C),
        },
        colors={
            "blue": Color("Blue", (0x02, 0x52, 0x77)),
            "green": Color("Green", (0x00, 0x40, 0x00)),
            "light_blue": Color("Light blue", (0x02, 0x78, 0x32)),
            "purple": Color("Purple", (0x50, 0x02, 0x77)),
        },
        timers={
            10: Action("Massage timer 10 minutes", 0x827B, delay_ms=100),
            20: Action("Massage timer 20 minutes", 0x827C, delay_ms=100),
            30: Action("Massage timer 30 minutes", 0x827D, delay_ms=100),
        },
    ),
}
