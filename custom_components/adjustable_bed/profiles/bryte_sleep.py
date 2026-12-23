"""First-generation Bryte mattresses, driven by the BRYTE Bed & Sleep Service app.

They advertise service 1234 and take requests without a session. The S models of
Bryte Balance advertise 681e and need a negotiated channel, and B2 mattresses
have no Bluetooth requests in this app, so neither belongs here.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import IntEnum
from typing import Final

from .bryte import MODELS, V3, version

SERVICE: Final = V3.service
FIRMWARE_INFO: Final = 6

# Firmware from which the app offers a control.
CLIMATE_LEVELS: Final = (1, 0, 0)
AIR_QUALITY: Final = (1, 0, 5)
NEUTRAL_BEFORE_BED: Final = (1, 0, 6)
HIGH_OVERNIGHT: Final = (1, 0, 13)
RECOVERY: Final = (1, 0, 20)


class Program(IntEnum):
    """Operation codes the mattress runs and reports."""

    WAVE = 0x01
    # Started by the vendor's own screens, never here.
    TEST_MAX_HEAT = 0x03
    TEST_HEAT = 0x04
    TEST_AMBIENT = 0x05
    TEST_COOL = 0x06
    TEST_MAX_COOL = 0x07
    BEFORE_BED = 0x0B
    OVERNIGHT = 0x0C
    WAKE_CLIMATE = 0x0D
    CLIMATE_TEST = 0x0E
    CHECK_SENSORS = 0x0F
    CHECK_AIR = 0x10
    CHECK_CLIMATE = 0x11
    WAKE_ASSIST = 0x12
    WAKE_WAVE = 0x13
    MANUAL = 0x14
    BOOST = 0x15
    MAX_HEAT = 0x16
    HEAT = 0x17
    COOL = 0x18
    MAX_COOL = 0x19
    POOR_AIR = 0x1B


LEVELS: Final = {
    "max_heat": Program.MAX_HEAT,
    "heat": Program.HEAT,
    "cool": Program.COOL,
    "max_cool": Program.MAX_COOL,
}
LEVEL_SECONDS: Final = 7200
BOOSTS: Final = {"warmer": 1, "cooler": 2}
# The stop request names a before-bed program for every timed one.
TIMED_CLIMATE: Final = (Program.BEFORE_BED, Program.MANUAL, *LEVELS.values())
# Other programs that heat or cool. Off must see and stop these too.
OTHER_CLIMATE: Final = (
    Program.TEST_MAX_HEAT,
    Program.TEST_HEAT,
    Program.TEST_AMBIENT,
    Program.TEST_COOL,
    Program.TEST_MAX_COOL,
    Program.CLIMATE_TEST,
    Program.CHECK_CLIMATE,
)
# The mattress starts these by itself, so a listed one may only be planned.
PLANNED_CLIMATE: Final = (Program.BEFORE_BED, Program.OVERNIGHT, Program.WAKE_CLIMATE, Program.WAKE_ASSIST)
WAKE_PROGRAMS: Final = (Program.WAKE_CLIMATE, Program.WAKE_ASSIST)
WAVE_MINUTES: Final = (5, 10, 15, 20, 25, 30)
# The app's fixed zones and level.
WAVE_SHAPE: Final = bytes((0x28, 3))
# Stands in for the operation number until the mattress reports the wave.
UNREPORTED: Final = 0xFF
START_REPORT_TIMEOUT: Final = 20
# How long after an end report to ask for the list, and how often to ask in vain.
CONFIRM_DELAY: Final = 2
MAX_UNANSWERED: Final = 3
# How often a stop asks what still runs, and how long it waits for each answer:
# a lost answer must leave time to stop the other programs.
STOP_POLL: Final = 2
STOP_REPLY_TIMEOUT: Final = 5
# Retries stop after this. Every listed program still gets its first stop and a new
# list, so lost answers can add a few STOP_REPLY_TIMEOUTs.
STOP_DEADLINE: Final = START_REPORT_TIMEOUT

FIRMNESS: Final[dict[str, tuple[int, ...]]] = {
    "medium": (50,) * 8,
    "soft": (20, 23, 0, 55, 0, 40, 15, 10),
    "sitting": (30, 40, 50, 60, 50, 40, 30, 20),
}


class Setting(IntEnum):
    """Side settings."""

    DYNAMIC_COILS = 0x01
    PRIVACY = 0x02
    WAKE_TIME = 0x03
    BED_TIME = 0x04
    BEFORE_BED = 0x09
    WAKE_WAVE = 0x0A
    OVERNIGHT = 0x0C
    WAKE_WARMING = 0x0D
    FIRMNESS = 0x0E
    WAKE_ASSIST = 0x0F
    SLEEP_ASSIST = 0x10
    OVERNIGHT_LEVEL = 0x11


# The app reads every setting but the overnight switch back from the mattress.
READ_BACK: Final = (
    Setting.DYNAMIC_COILS,
    Setting.PRIVACY,
    Setting.BEFORE_BED,
    Setting.WAKE_WAVE,
    Setting.WAKE_WARMING,
    Setting.FIRMNESS,
    Setting.WAKE_ASSIST,
    Setting.SLEEP_ASSIST,
    Setting.OVERNIGHT_LEVEL,
)
# Values for on and off. Privacy and the wake wave are numbered the other way.
SWITCHES: Final = {
    Setting.PRIVACY: (2, 1),
    Setting.SLEEP_ASSIST: (1, 2),
    Setting.WAKE_ASSIST: (1, 2),
    Setting.OVERNIGHT: (1, 2),
    Setting.WAKE_WARMING: (1, 2),
    Setting.WAKE_WAVE: (2, 1),
}
BEFORE_BED: Final = {"warm": 1, "cool": 2, "neutral": 4, "off": 3}
OVERNIGHT_LEVELS: Final = {"low": 1, "medium": 2, "high": 4}


def before_bed_options(firmware: tuple[int, ...]) -> tuple[str, ...]:
    return tuple(
        name for name in BEFORE_BED if name != "neutral" or firmware >= NEUTRAL_BEFORE_BED
    )


def overnight_options(firmware: tuple[int, ...]) -> tuple[str, ...]:
    return tuple(name for name in OVERNIGHT_LEVELS if name != "high" or firmware >= HIGH_OVERNIGHT)


CHECK_SECONDS: Final = {
    Program.CHECK_SENSORS: 50,
    Program.CHECK_AIR: 270,
    Program.CHECK_CLIMATE: 95,
}
# Broadcasts whose length counts pairs of a test number and its result.
AIR_RESULTS, SENSOR_RESULTS, CLIMATE_RESULTS = 13, 14, 24
CHECK_RESULTS: Final = (AIR_RESULTS, SENSOR_RESULTS, CLIMATE_RESULTS)
PASSED: Final = 1


def _air_tests() -> dict[int, str]:
    tests = {}
    for index in range(48):
        zone, step = divmod(index, 3)
        side = "Left" if zone < 8 else "Right"
        tests[index + 1] = f"{side} zone {zone % 8 + 1} {('inflate', 'deflate', 'hold')[step]}"
    # The app drops these four results.
    for dropped in (22, 23, 46, 47):
        del tests[dropped]
    return tests | {49 + pump: f"Pump {pump + 1}" for pump in range(6)}


_CLIMATE_PARTS: Final = (
    "exhaust fan",
    "sleeper fan",
    "coolers 1 and 2",
    "coolers 3 and 4",
    "heater",
    "sleeper heat sink",
    "exhaust heat sink",
)
TESTS: Final[dict[int, dict[int, str]]] = {
    AIR_RESULTS: _air_tests(),
    SENSOR_RESULTS: {
        13: "Left mattress temperature",
        18: "Right mattress temperature",
        33: "Left upper sleeper temperature",
        35: "Left lower sleeper temperature",
        37: "Right upper sleeper temperature",
        39: "Right lower sleeper temperature",
    },
    CLIMATE_RESULTS: {
        first + index: f"{side} {part}"
        for first, side in ((1, "Left"), (16, "Right"))
        for index, part in enumerate(_CLIMATE_PARTS)
    }
    | {15: "Left intake CO2", 30: "Right intake CO2"},
}


def advertised(data: Mapping[str, bytes]) -> str | None:
    """Read the mattress type. Jensen beds share the service, but send no such record."""
    raw = next((value for key, value in data.items() if key.lower() == SERVICE), b"")
    kind = raw[3:5].decode("latin1")
    # Three bytes, the type and an eight-byte serial number.
    return kind if len(raw) >= 13 and re.fullmatch(r"[A-Z][0-9]", kind) else None


def supported(kind: str) -> bool:
    return kind != "B2" and kind not in MODELS


def needs_session(software: str) -> bool:
    """Whether the Bluetooth software is one Bryte Balance authorizes."""
    try:
        return version(software) >= (4, 0)
    except ValueError:
        return False
