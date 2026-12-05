"""MattressPoint 1.0.3 (5) over Okin N-frame."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from types import MappingProxyType
from typing import Final

from ..codec import okin_nframe as codec
from ..execution import ExecutionCapabilities
from .okin_nframe import Hold, OkinNFrameProfile

REFRESH_MS: Final = 300
RELEASE_MS: Final = 100
LIGHT_RELEASE_DELAY_MS: Final = 200
SAVE_MS: Final = 6000
MASSAGE_REFRESH_MS: Final = 200
MASSAGE_REPLY_TIMEOUT_S: Final = 1.0
CLOCK_OFFSETS: Final = (0, 500)
ALARM_OFFSETS: Final = (0, 300, 600)
QUERY_OFFSETS: Final = (0, 200)
ALARM_REFRESH_OFFSETS: Final = tuple(200 + offset for offset in QUERY_OFFSETS)
# These words are this app's frozen literals, expressed in codec byte order.
MOTORS: Final = MappingProxyType(
    {
        "back": (0x01, 0x02),
        "legs": (0x04, 0x08),
        "both": (0x05, 0x0A),
        "head_tilt": (0x10, 0x20),
        "lumbar": (0x40, 0x80),
    }
)
PRESETS: Final = MappingProxyType(
    {
        "flat": 0x08000000,
        "zero_g": 0x00001000,
        "tv": 0x00004000,
        "lounge": 0x00002000,
        "anti_snore": 0x00008000,
    }
)
PRESETS_BY_BOX: Final = MappingProxyType({
    "BOX2422": tuple(PRESETS),
    "BOX2442": ("flat", "zero_g"),
})
ALARM_ACTIONS: Final = MappingProxyType({
    "massage": 0x08,
    "memory_1": 0x05,
    "zero_g": 0x01,
    "lounge": 0x02,
    "tv": 0x03,
})
MASSAGE: Final = MappingProxyType(
    {
        "on": 0x00000100,
        "off": 0x02000000,
        "timer": 0x00000200,
        "head_up": 0x00000800,
        "head_down": 0x00800000,
        "foot_up": 0x00000400,
        "foot_down": 0x01000000,
        "wave_up": 0x10000000,
        "wave_down": 0x04000000,
    }
)
MASSAGE_HOLDS: Final = MappingProxyType({
    "massage_on": "on", "massage_off": "off", "massage_timer": "timer",
})
LIGHT: Final = codec.frame40(0x00020000)
RESET: Final = codec.frame40(0x08001000)
STOP: Final = codec.frame40(0)
MASSAGE_QUERY: Final = codec.request(0xB0)
ALARM_QUERY: Final = codec.request(0xC0)
ALARM_DISABLE: Final = codec.alarm((0, 0, 0, 0, 0, 0, 0))
VARIANTS: Final = MappingProxyType({"BOX2422": "BOX2422", "BOX2442": "BOX2442"})
_BASE = OkinNFrameProfile(
    key="mattresspoint",
    name="MattressPoint",
    bed_types=("mattresspoint",),
    width=5,
    write="no_response",
    envelope="plain",
    hold=Hold(repeat_ms=REFRESH_MS, releases=1, release_after_ms=RELEASE_MS),
    keys=MappingProxyType(
        {
            **{
                f"{axis}_{direction}": word
                for axis, words in MOTORS.items()
                for direction, word in zip(("up", "down"), words, strict=True)
            },
            **PRESETS,
        }
    ),
)
PROFILES: Final = MappingProxyType(
    {
        variant: replace(
            _BASE,
            key=f"mattresspoint:{variant}",
            name=f"MattressPoint {variant}",
            axes=axes,
            execution=ExecutionCapabilities(
                hold="stream",
                hold_controls=frozenset(
                    f"{axis}_{direction}" for axis in axes for direction in ("up", "down")
                ).union(PRESETS_BY_BOX[variant], MASSAGE_HOLDS),
            ),
        )
        for variant, axes in (
            ("BOX2422", ("back", "legs", "both")),
            ("BOX2442", ("back", "legs", "both", "head_tilt", "lumbar")),
        )
    }
)


def advertised_box(manufacturer_data: Mapping[int, bytes]) -> str | None:
    """Use the first manufacturer value. An incomplete index 4 selects no box."""
    payload = next(iter(manufacturer_data.values()), None)
    if payload is None or len(payload) == 4:
        return None
    return "BOX2422" if len(payload) >= 5 and payload[4] == 2 else "BOX2442"


def clock(now: datetime) -> bytes:
    return codec.clock(
        (now.year - 2000, now.month, now.day, now.isoweekday(), now.hour, now.minute, now.second)
    )


def massage_timer_bucket(remaining_raw: int) -> int:
    """Decode the reported timer bucket used by the app."""
    return (remaining_raw + 599) // 600 if 0 < remaining_raw <= 1800 else 0


def alarm(
    *,
    repeat: int,
    mode: int,
    hour: int,
    minute: int,
    now_hour: int,
    now_minute: int,
    weekday: int,
) -> bytes:
    """Encode a weekday mask or the app's local one-shot selection."""
    if repeat == 128:
        today = (hour, minute) > (now_hour, now_minute)
        repeat = (
            (1 if weekday == 7 else 128 >> (7 - weekday))
            if today
            else (2 if weekday == 7 else 128 >> (6 - weekday))
        )
    return codec.alarm((repeat, mode, hour, minute, 0, 1, 0))


def weekday_bit(day: int) -> int:
    """Convert HA's Monday-first index to MattressPoint's Sunday-first bit."""
    return 1 << ((day + 1) % 7)
