"""The Stareep S3 mattress: what each model has and the records that control it.

From Stareep 1.0.2, which names the same beds as the later builds and has the
same carrier. In every record ``FF`` leaves a field as it is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import time
from typing import Final

from .sensai import Limits, Side
from .stareep import FI_BLIND_BOX_ANGLES, FI_SCENES

FIRMNESS: Final = Limits(30, 100)
HEAT_TEMPERATURE: Final = Limits(30, 42)
BREATHING_INTERVAL: Final = Limits(1, 5)
VOLUME: Final = Limits(0, 100)
ALARM_SLOTS: Final = 3
# Settings the app repeats because one write can get lost.
REPEAT_MS: Final = 500

# Mattress cell per part of the body, for the left and the right side. The S3
# Pro shows eight parts on six cells, so two of its cells carry two names.
type Zones = dict[str, tuple[int, int]]


@dataclass(frozen=True, slots=True)
class Model:
    """One S3 model's mattress."""

    zones: Zones
    # What the sleep aid can do besides being off.
    sleep_aids: tuple[str, ...] = ("massage", "floating")
    locks: bool = True
    heat: bool = False
    # Heart and breathing rates, snoring and presence come from the mattress.
    # Later builds leave the S3 Air and S3 out.
    sleep_signs: bool = False
    snore_relief: bool = False
    # Firmness of a whole side, automatic firmness, breathing light and music.
    ultra: bool = False


MODELS: Final = {
    "mi01": Model(
        {"shoulder": (1, 4), "waist": (2, 5), "hip": (3, 6)}, sleep_aids=("massage",), locks=False
    ),
    "mi10": Model(
        {
            "left_shoulder": (1, 7), "right_shoulder": (4, 10), "waist": (3, 9),
            "left_hip": (5, 11), "right_hip": (2, 8),
        }
    ),
    "mi20": Model(
        {
            "left_shoulder": (1, 7), "right_shoulder": (6, 12), "back_and_calf": (3, 9),
            "waist_and_thigh": (4, 10), "left_hip": (5, 11), "right_hip": (2, 8),
        },
        heat=True, sleep_signs=True, snore_relief=True,
    ),
    "mi30": Model(
        {
            "left_shoulder": (1, 11), "right_shoulder": (6, 16), "back": (3, 13), "waist": (8, 18),
            "left_hip": (7, 17), "right_hip": (2, 12), "thigh": (4, 14), "calf": (9, 19),
            "overall": (5, 15),
        },
        heat=True, sleep_signs=True, snore_relief=True, ultra=True,
    ),
}
ZONES: Final = tuple(dict.fromkeys(zone for model in MODELS.values() for zone in model.zones))

MODE: Final[dict[Side, int]] = {"left": 0x68, "right": 0x69}
SET_PRESSURE: Final = 0x8B
PRESSURE: Final = 0x8C
# What only a mattress reports, so it answers although the frame has no motors.
MATTRESS_REPORTS: Final = frozenset({*MODE.values(), PRESSURE})
HEAT: Final = 0x66
ALARMS: Final[dict[Side, int]] = {"left": 0x6A, "right": 0x6B}
ALARM_ACTION: Final = 0x91
ALARM_LIFT: Final = 0x9E
SNORE_ACTION: Final = 0x90
SCHEDULE: Final = 0x58
CHILD_LOCK: Final = 0x8D
KEY_TONE: Final = 0x93
BREATHING: Final = 0xA5
MUSIC: Final = 0xD1
VERSIONS: Final = {0x14: "firmware", 0x3F: "algorithm", 0x15: "bluetooth"}
# How long the app leaves a control alone after a change, in seconds.
QUIET_SECONDS: Final = {
    PRESSURE: 15, HEAT: 10, CHILD_LOCK: 5, KEY_TONE: 5, BREATHING: 3, MUSIC: 3,
    **dict.fromkeys((*MODE.values(), *ALARMS.values()), 10),
}

AUTO, SLEEP_AID, SNORE = range(3)
SLEEP_AIDS: Final = {"off": 0, "massage": 1, "floating": 2}
# The first mode byte also carries the S3 Ultra's automatic firmness.
AUTO_FIRMNESS: Final = {False: 0x0F, True: 0x1F}
SNORE_ACTIONS: Final = {"mattress": 1, "base": 2, "mattress_and_base": 3}
ALARM_ACTIONS: Final = {"mattress": 1, "mattress_and_base": 3}
ALARM_LIFTS: Final = {"off": None, "20": 0x07, "30": 0x0A, "40": 0x0E}
HEAT_MINUTES: Final = {
    "15_minutes": 15, "30_minutes": 30, "45_minutes": 45, "1_hour": 60,
    "2_hours": 120, "4_hours": 240, "8_hours": 480,
}
BREATHING_MINUTES: Final = {"10_minutes": 10, "8_hours": 480, "10_hours": 600}
MUSIC_MINUTES: Final = {
    "off": 0, "15_minutes": 15, "30_minutes": 30, "45_minutes": 45,
    "1_hour": 60, "2_hours": 120, "4_hours": 240,
}
MUSIC_ORDERS: Final = {"in_order": 0, "repeat_track": 1, "shuffle": 2}
MUSIC_SOURCES: Final = {"Sleep music": 0, "Bluetooth": 1}
_HEAT_REGION: Final[dict[Side, int]] = {"left": 0x20, "right": 0x02}
HEAT_SIDES: Final = {region: side for side, region in _HEAT_REGION.items()}
# The motor travel page: where each motor may start and stop, and a calibration run.
TRAVEL: Final = {
    f"{action}_{axis}_travel": (label.format(axis), bytes((0x74, code, location)))
    for axis, location in (("head", 2), ("foot", 4))
    for action, label, code in (
        ("start", "Set {} travel start", 1),
        ("end", "Set {} travel end", 2),
        ("reset", "Reset {} travel limits", 0xAA),
    )
} | {"calibrate_travel": ("Calibrate motor travel", b"\x67\xaa")}

# Back and leg degrees of the one-tap positions the motor base takes in one record.
ANTI_SNORE_ANGLES: Final = (12, 0)
SCENES: Final = {
    "assist_standing": ("Assist standing", (40, 0)),
    **{
        name: (FI_SCENES[name].label, angles)
        for name, angles in {
            "remove_class_smell": (5, 40), "relieve_pressure": (5, 40),
            "search_beat_spread": (60, 20), "watch_short_videos": (45, 20),
            "leg_lift_relax": (5, 40), "postpartum_recovery": (10, 45),
            "breastfeeding": (60, 20), "prevent_spitting_up": (3, 0),
            "little_swallow_fly": (40, 40), "apply_face_mask": (5, 40),
            "sleep_beauty_sleep": (5, 0), "clear_shopping_cart": (45, 15),
            "zero_pressure_sleep": (10, 25), "focus_study": (50, 15),
            "post_exercise_relax": (0, 25), "i_am_lucky_king": (52, 20),
            "entertainment_moment": (60, 20),
        }.items()
    },
}
RANDOM_ANGLES: Final = FI_BLIND_BOX_ANGLES
# Firmware from before the comfort modes gets their positions instead.
COMFORT_MODE_FIRMWARE: Final = (0, 0, 68)
OLD_COMFORT_ANGLES: Final = {"relax_after_standing": (5, 20), "edema_relief": (0, 20)}


def angles(back: int, legs: int) -> bytes:
    """A base position. The bed counts in steps and moves at least three of them."""

    def steps(degrees: int, size: float) -> int:
        return min(max(int(degrees / size + 0.5), 3), 20) if degrees > 0 else 0

    return bytes((0x18, steps(back, 2.75), steps(legs, 1.75), 0xFF, 0xFF, 8, 8))


def firmness(cells: tuple[int, ...], percent: int) -> bytes:
    """Fill every given cell to one level. The bed counts 0 to 180."""
    mask = sum(1 << cell - 1 for cell in cells)
    return bytes((SET_PRESSURE,)) + b"\xff" * 40 + mask.to_bytes(4, "big") + (percent * 180 // 100).to_bytes(2, "big")


def pressures(payload: bytes) -> tuple[int | None, ...]:
    """The level of each of the 20 cells in percent."""
    if len(payload) < 40:
        return ()
    words = (int.from_bytes(payload[at:at + 2], "big") for at in range(0, 40, 2))
    return tuple(round(word * 100 / 180) if word <= 180 else None for word in words)


def mode(side: Side, field: int, value: int) -> bytes:
    fields = bytearray(b"\xff" * 3)
    fields[field] = value
    return bytes((MODE[side],)) + fields


def heating(side: Side, celsius: int, minutes: int) -> bytes:
    """Heat now for a while; zero minutes turns it off."""
    return (
        bytes((HEAT, _HEAT_REGION[side])) + b"\xff" * 7 + bytes((celsius,)) + minutes.to_bytes(2, "big")
    )


def heating_timer(side: Side, start: time, end: time, days: int, celsius: int) -> bytes:
    return bytes((
        HEAT, _HEAT_REGION[side], 1, start.hour, start.minute, end.hour, end.minute, days, celsius,
        0xFF, 0xFF, 0xFF,
    ))


def heating_timer_off(side: Side) -> bytes:
    return bytes((HEAT, _HEAT_REGION[side], 0, 0, 0, 0, 0, 0x1F, 30, 0xFF, 0xFF, 0xFF))


def alarms(side: Side, slots: bytes) -> bytes:
    """All three alarms of a side: on, hour, minute and days (bit 0 is Monday) each."""
    return bytes((ALARMS[side],)) + slots


def alarm_action(side: Side, action: str) -> bytes:
    code = ALARM_ACTIONS[action]
    return bytes((ALARM_ACTION, code, 0xFF) if side == "left" else (ALARM_ACTION, 0xFF, code))


def alarm_lift(option: str) -> bytes:
    code = ALARM_LIFTS[option]
    return bytes((ALARM_LIFT, 0xFF, 0) if code is None else (ALARM_LIFT, 1, code)) + bytes(4)


def snore_action(action: str) -> bytes:
    return bytes((SNORE_ACTION, SNORE_ACTIONS[action], SNORE_ACTIONS[action]))


def schedule(side: Side, start: time, end: time) -> bytes:
    """Bedtime. The end comes before the start on the wire."""
    fields = bytes((end.hour, end.minute, start.hour, start.minute))
    kept = b"\xff" * 4
    return bytes((SCHEDULE,)) + (fields + kept if side == "left" else kept + fields)


def query(*selector: int) -> bytes:
    return bytes((0x94, *selector))


def music(*, last: int, **fields: int) -> bytes:
    """Change some fields of the player and repeat the last byte the bed reported."""
    values = [0xFF] * len(MUSIC_FIELDS)
    for name, value in fields.items():
        values[MUSIC_FIELDS.index(name)] = value
    return bytes((MUSIC, *values, last))


MUSIC_FIELDS: Final = ("list", "play", "track", "step", "volume", "timer", "order", "source")


@dataclass(frozen=True, slots=True)
class Breathing:
    """The breathing light. Every change repeats the other fields the bed reported."""

    on: bool
    interval: int
    minutes: int
    last: int

    @classmethod
    def parse(cls, payload: bytes) -> Breathing | None:
        if len(payload) < 6 or payload[0] not in (0, 1):
            return None
        return cls(
            payload[0] == 1, payload[1],
            int.from_bytes(payload[2:4], "big"), int.from_bytes(payload[4:6], "big"),
        )

    def record(self) -> bytes:
        return (
            bytes((BREATHING, self.on, self.interval))
            + self.minutes.to_bytes(2, "big") + self.last.to_bytes(2, "big")
        )


def version(text: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"[vV]?(\d+)\.(\d+)\.(\d+)(?:\D.*)?", text.strip("\x00 "))
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


