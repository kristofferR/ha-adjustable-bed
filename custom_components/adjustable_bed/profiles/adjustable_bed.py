"""Adjustable bed 1.2.1. The BLE table and the app layout are independent."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

from ..codec import okin_5a, okin_nframe
from ..execution import STREAM_HOLD, ExecutionCapabilities
from .okin_nframe import ADJUSTABLE_LUMBAR_KEYS


@dataclass(frozen=True, kw_only=True)
class AdjustableAppProfile:
    key: str
    table: str
    frames: Mapping[str, bytes]
    execution: ExecutionCapabilities

    def frame(self, action: str, side: int | None = None) -> bytes:
        if (
            self.table == "35_22_01"
            and side is not None
            and action in STAR_KEYS
            and action != "stop"
        ):
            page, key = STAR_KEYS[action]
            return okin_5a.sided_command(key, page, side)
        return self.frames[action]


Layout = Literal["legacy", "normal", "base", "massage", "split"]
NORMAL_NAME: Final = "star252202"
SPLIT_NAME: Final = "star254205"
LAYOUT_CHOICES: Final = {
    "legacy": "Legacy controls",
    "auto": "Use the Bluetooth name",
    "base": "Two actuators and under-bed light",
    "massage": "Two actuators, massage and under-bed light",
}


def layout_for_name(name: object, choice: object = None) -> Layout:
    if not isinstance(choice, str) or choice not in LAYOUT_CHOICES or choice == "legacy":
        return "legacy"
    name = name.lower() if isinstance(name, str) else ""
    if name.startswith(SPLIT_NAME):
        return "split"
    if name.startswith(NORMAL_NAME):
        if choice == "massage":
            return "massage"
        return "base" if choice == "base" else "normal"
    return "legacy"


START_STATE_MS: Final = 100
START_MASSAGE_MS: Final = 400
LIGHT_REFRESH_MS: Final = 300
TIMER_MINUTES: Final = (10, 20, 30)


def timer_frame(minutes: int, side: int | None = None) -> bytes:
    return okin_5a.extended(0x07, TIMER_MINUTES.index(minutes) + 1, side=side)


# Literal parameters matched to the app's frozen command rows.
STAR_KEYS: Final = MappingProxyType(
    {
        "head_up": (0x30, 0x00),
        "head_down": (0x30, 0x01),
        "feet_up": (0x30, 0x02),
        "feet_down": (0x30, 0x03),
        "stop": (0x30, 0x0F),
        "flat": (0x30, 0x10),
        "anti_snore": (0x30, 0x16),
        "lounge": (0x30, 0x12),
        "incline": (0x30, 0x11),
        "zero_g": (0x30, 0x13),
        "save_anti_snore": (0x30, 0x93),
        "save_lounge": (0x30, 0x91),
        "save_incline": (0x30, 0x92),
        "save_zero_g": (0x30, 0x90),
        "light": (0x30, 0x71),
        "wave_1": (0x30, 0x52),
        "wave_2": (0x30, 0x53),
        "wave_3": (0x30, 0x54),
        "massage_stop": (0x30, 0x6F),
        "massage_on": (0x30, 0x52),
        "massage_up": (0x40, 0x60),
        "massage_down": (0x40, 0x61),
        "voice_stop": (0x30, 0x1F),
        "head_feet_up": (0x30, 0x0C),
        "head_feet_down": (0x30, 0x0D),
        "memory_1": (0x30, 0x1A),
        "memory_2": (0x30, 0x1B),
        "save_memory_1": (0x30, 0x94),
        "save_memory_2": (0x30, 0x95),
        "white_light": (0x30, 0x89),
        "light_on": (0x30, 0x73),
        "light_off": (0x30, 0x74),
        "light_up": (0x30, 0x80),
        "light_down": (0x30, 0x81),
        "wave_step": (0x30, 0x58),
        "massage_head_up": (0x30, 0x60),
        "massage_head_down": (0x30, 0x61),
        "massage_foot_up": (0x30, 0x62),
        "massage_foot_down": (0x30, 0x63),
        "reset_memory": (0x40, 0x37),
        **{
            f"voice_{axis}_{direction}": (0x40, key + offset)
            for axis, key in (("head", 0x00), ("feet", 0x02), ("lumbar", 0x06))
            for direction, offset in (("up", 0), ("down", 1))
        },
    }
)

# The split spoken recalls/saves always specify the receiver themselves.
SIDE_PRESETS: Final = {
    "flat": 0x10,
    "incline": 0x11,
    "lounge": 0x12,
    "zero_g": 0x13,
    "anti_snore": 0x16,
    "memory_1": 0x1A,
    "memory_2": 0x1B,
    "save_zero_g": 0x90,
    "save_lounge": 0x91,
    "save_incline": 0x92,
    "save_memory_1": 0x94,
    "save_memory_2": 0x95,
}
SIDES: Final = {"left": 1, "right": 2}


def side_voice_preset(action: str, side: str) -> bytes:
    return okin_5a.sided_command(SIDE_PRESETS[action], okin_5a.ALTERNATE, SIDES[side])


def all_motion(down: bool) -> bytes:
    return okin_5a.sided_command(int(down), okin_5a.ALTERNATE, 0)


def _frames(table: str) -> Mapping[str, bytes]:
    if table == "35_22_01":
        return MappingProxyType(
            {
                **{action: okin_5a.command(key, page) for action, (page, key) in STAR_KEYS.items()},
                "check_state": okin_5a.request(0x0B),
                "check_massage": okin_5a.request(0xB0),
            }
        )
    return MappingProxyType(
        {
            **{
                action: okin_nframe.frame(word, 8)
                for action, word in ADJUSTABLE_LUMBAR_KEYS.items()
            },
            **(
                {
                    "check_state": b"\x00\x0b",
                    "memory_1": okin_nframe.frame(0x0001000000000000, 8),
                    "memory_2": okin_nframe.frame(0x0004000000000000, 8),
                    "wave_step": okin_nframe.frame(0x1000000000000000, 8),
                }
                if table == "25_42_02"
                else {}
            ),
            "check_massage": bytes((2, 4)),  # Raw query, outside the N-frame envelope.
        }
    )


PROFILES: Final = MappingProxyType(
    {
        table: AdjustableAppProfile(
            key=key,
            table=table,
            frames=_frames(table),
            # P2 includes a single-start lumbar route, so its entire profile
            # uses the conservative latched ceiling, including touch motors.
            execution=ExecutionCapabilities(hold="latched") if table == "35_22_01" else STREAM_HOLD,
        )
        for table, key in (
            ("25_42_02", "adjustable_bed_star"),
            ("35_22_01", "adjustable_bed_star_5a"),
            ("36_33_04a", "adjustable_bed_okin"),
        )
    }
)
VOICE_MOTORS: Final = tuple(
    f"voice_{axis}_{direction}"
    for axis in ("head", "feet", "lumbar")
    for direction in ("up", "down")
)
VOICE_PRESETS: Final = (
    "flat",
    "zero_g",
    "anti_snore",
    "lounge",
    "incline",
)
VOICE_FINITE: Final = (
    *VOICE_PRESETS,
    "light",
    "wave_1",
    "wave_2",
    "wave_3",
    "massage_on",
    "massage_stop",
)


@dataclass(frozen=True, slots=True)
class MassageStatus:
    timer_minutes: int | None
    wave: int
    head: int
    foot: int
    change_white: bool


def massage_status(data: bytes) -> MassageStatus | None:
    """Decode the P2 reply. Its timer rule returns 1 for a nonzero low byte."""
    if len(data) < 3 or not data.startswith(b"\xa5\x0b"):
        return None
    # The app's byte reader returns zero for missing fields. The timer's high
    # byte is tested for a zero guard but does not contribute to its result.
    values = data.ljust(16, b"\x00")
    return MassageStatus(
        10 if values[5] else None,
        values[6] & 0x0F,
        values[7] & 0x0F,
        values[7] >> 4,
        values[15] >> 4 == 1,
    )
