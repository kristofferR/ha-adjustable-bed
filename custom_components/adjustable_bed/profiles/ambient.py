"""Explicit M3 Ambient layouts and the app's direct BLE control ranges."""

from typing import Final

from ..codec.ambient import Coordinates, Side
from ..codec.ambient_climate import Zones

ONE_PIECE: Final = "one_piece"
SPLIT: Final = "split"
LAYOUTS: Final = {ONE_PIECE: "One-piece", SPLIT: "Split"}

SERVICE: Final = "6e40fffe-b5a3-f393-e0a9-e50e24dcca9e"
WRITE: Final = "6e40aa02-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY: Final = "6e40aa03-b5a3-f393-e0a9-e50e24dcca9e"

SIDES: Final = {"left": Side.LEFT, "right": Side.RIGHT}
AXIS_LIMITS: Final = {"head": 60, "feet": 24, "neck": 7}
PRESETS: Final = {
    "flat": Coordinates(0, 0, 0),
    "tv": Coordinates(41, 16, 0),
    "zero_g": Coordinates(23, 24, 0),
    "anti_snore": Coordinates(9, 0, 0),
}
HEAT_LEVEL_MAX: Final = 30
HEAT_HIGH_POWER_LEVEL: Final = 24
HEAT_HIGH_POWER_TIMER_HOURS: Final = 2
HEAT_LOW_POWER_TIMER_HOURS: Final = 12
HEAT_TIMER_HOURS: Final = (HEAT_HIGH_POWER_TIMER_HOURS, HEAT_LOW_POWER_TIMER_HOURS)

WRITE_PACING: Final = 0.100
WRITE_TIMEOUT: Final = 10.0
SAMPLE_TIMEOUT: Final = 2.0
HEAT_PROBE_INTERVAL: Final = 0.800
HEAT_PROBES: Final = 4
HEAT_TIMEOUT: Final = 5.0
HEAT_TIMER_DELAY: Final = 3.0
# Longest waits before each try to start a shut-off timer that an interruption left
# out. A reconnect ends the wait.
HEAT_TIMER_RETRIES_S: Final = (HEAT_TIMEOUT, 15.0, 60.0, 120.0, 300.0)


def picker_value(channel: int) -> int:
    """Map an HA RGB component to the app's rounded 0–120 picker value."""
    return (channel * 120 + 127) // 255


def heat_timer_hours(zones: Zones) -> int | None:
    """The app's timer for these levels; None with the heat off."""
    if max(zones) == 0:
        return None
    high = max(zones) >= HEAT_HIGH_POWER_LEVEL
    return HEAT_HIGH_POWER_TIMER_HOURS if high else HEAT_LOW_POWER_TIMER_HOURS


def heat_transition_timer(previous: Zones, requested: Zones) -> int | None:
    """Choose the app's timer when the full-bed heat power changes."""
    hours = heat_timer_hours(requested)
    return None if hours == heat_timer_hours(previous) else hours


def picker_color(red: int, green: int, blue: int) -> tuple[int, int, int]:
    """Display confirmed channel bytes on HA's 0–255 color scale."""
    return (
        min(red, 120) * 255 // 120,
        min(green, 120) * 255 // 120,
        min(blue, 120) * 255 // 120,
    )
