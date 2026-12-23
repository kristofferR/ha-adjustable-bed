"""Mianchong Sleep 1.0.32 (Ogawa): the bed base and the AI air mattress."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

APP: Final = "Mianchong Sleep"
BASE: Final = "bed_base"
MATTRESS: Final = "air_mattress"
CHOICES: Final = {
    BASE: "Smart bed base (back and legs move)",
    MATTRESS: "AI air mattress (six zones)",
}

# The app knows these names. Its server holds the rest of the list.
BASE_NAMES: Final = ("Bedstead_L", "Bedstead_R")
# Either product.
SHARED_NAME: Final = "MB-650"


def direction(names: Iterable[str | None]) -> int:
    """The byte that starts every bed base command, chosen by the exact Bluetooth name."""
    return 0x52 if any(name in BASE_NAMES for name in names) else 0x00


# Seconds, from the app.
HEARTBEAT: Final = 2.0
REPLY: Final = 1.0
MODE_INTERVAL: Final = 0.2
POLL: Final = 1.0
# How often the app writes a command that gets no reply.
ATTEMPTS: Final = 6
ALARM_INTERVAL: Final = 0.1
# The app's first wait for a part of a stored day.
PART_REPLY: Final = 10.0
SLEEP_OFF_DELAY: Final = 0.1

# Limits of Home Assistant's own.
WRITE_TIMEOUT: Final = 5.0
# How long the bed may take to report the preset it was sent to.
MOVE_START: Final = 2.0
# The longest a preset is followed before it is stopped.
MOVE_LIMIT: Final = 90.0
STOP_ATTEMPTS: Final = 3
# How long Stop waits for the mode before it stops everything.
STOP_REPLY: Final = 0.5
ALARM_ATTEMPTS: Final = 30

# Bed base operations. The bed reports the same number as its mode while one runs.
QUERY: Final = 0x00
RESETTING: Final = 0x01
IDLE: Final = 0x02
BRAKE: Final = 0x03
RESET: Final = 0x04
MOTORS: Final = {"back": (0x05, 0x06), "legs": (0x07, 0x08)}
MOTOR_OPERATIONS: Final = tuple(op for pair in MOTORS.values() for op in pair)
ENTERTAINMENT: Final = 0x0A
ZERO_GRAVITY: Final = 0x0B
SAVE_ANGLE: Final = 0x0C
SAVED_ANGLE: Final = 0x0D
GET_UP: Final = 0x0E
SLEEP_PROGRAM: Final = 0x11
STILL: Final = (IDLE, BRAKE)

ACTIVITIES: Final = {
    RESETTING: "lowering",
    IDLE: "idle",
    BRAKE: "stopped",
    RESET: "lowering",
    0x05: "back_up",
    0x06: "back_down",
    0x07: "legs_up",
    0x08: "legs_down",
    ENTERTAINMENT: "entertainment",
    ZERO_GRAVITY: "zero_gravity",
    SAVED_ANGLE: "saved_position",
    GET_UP: "get_up",
    SLEEP_PROGRAM: "sleep_program",
}

EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)

# States of the bed base's own sleep sensor.
SENSOR_UNKNOWN: Final = 0
SENSOR_MOVEMENT: Final = 1
SENSOR_OUT_OF_BED: Final = 2

# Air mattress
STANDBY: Final = 0
ADAPTIVE: Final = 2
MANUAL: Final = 5
# What the mattress reports, and the mode a command that keeps it sends.
WORK: Final = {0: STANDBY, 1: ADAPTIVE, 2: ADAPTIVE, 3: ADAPTIVE, 4: MANUAL, 5: MANUAL, 6: MANUAL}
ADJUSTING: Final = (2, 5)
MODES: Final = {STANDBY: "standby", ADAPTIVE: "adaptive", MANUAL: "manual"}
FIRMNESS: Final = ("soft", "medium", "firm")
SLEEP_AIDS: Final = ("off", "wave", "breath")
TIMERS: Final = {"none": 0, "15": 900, "20": 1200, "30": 1800}
# The app's main page sends this for every zone.
NEUTRAL_ZONES: Final = (5,) * 6
PRESSURES: Final = ("head", "shoulder", "back", "waist", "hip", "leg")
FAULTS: Final = {"overheated": 1, "pump": 2, "leak": 4}

_VERSION: Final = re.compile(r"[^V]*V[^V]*V([0-9.]+)_[^_]*")


def stores_rates(version: str | None) -> bool:
    """Whether this firmware keeps heart and breathing rates, by the app's version rule."""
    match = _VERSION.fullmatch(version or "")
    digits = match[1].replace(".", "") if match else ""
    return bool(digits) and int(digits) > 104
