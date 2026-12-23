"""星港智能 (SleepyQ) 1.1.3, smart air beds with two Bluetooth protocols."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Final

from ..codec import sleepyq as codec

PREFIX: Final = "XG0B"
# Other names the app knows. It cannot add them, so only the user can choose them.
OTHER_NAMES: Final = ("XL01", "XL02", "XL03", "Z012")
PLAIN_SERVICE: Final = "00003000-0606-0505-0404-030302020101"
SERVICES: Final = (codec.SERVICE_UUID, PLAIN_SERVICE)
# The phone number the bed gets with the clock. Optional, and private.
CONF_ACCOUNT: Final = "sleepyq_account"

SIDES: Final = ("left", "right")
ZONES: Final = ("shoulder", "waist", "hip", "leg")
ZONE_LEVELS: Final = range(15, 101, 5)


class Lift(StrEnum):
    """The bed type, which the app gets from its server."""

    NONE = "none"
    WHOLE = "whole"
    SPLIT = "split"


LIFTS: Final = {
    Lift.NONE: "No lift controls",
    Lift.WHOLE: "Head and foot lift",
    Lift.SPLIT: "Split heads with a shared foot",
}
# Axis -> the report bytes the app reads it from. The encrypted order differs.
PLAIN_REPORT: Final = {
    Lift.WHOLE: {"back": 1, "legs": 3},
    Lift.SPLIT: {"back": 0, "right_back": 1, "legs": 3},
}
ENCRYPTED_REPORT: Final = {
    Lift.WHOLE: {"back": 1, "legs": 3},
    Lift.SPLIT: {"back": 0, "right_back": 2, "legs": 3},
}
LIFT_STEP: Final = 5
# Head and foot in percent, with the app's label in words.
PRESETS: Final[Mapping[str, tuple[int, int, str]]] = {
    "flat": (0, 0, "Flat"),
    "zero_g": (50, 100, "Zero gravity"),
    "reading": (100, 100, "Reading"),
    "legs_up": (0, 100, "Relax legs"),
    "get_up": (100, 0, "Get-up assist"),
    "golden_15": (25, 0, "15 degree recline"),
}


class Mode:
    """Bed mode values. Privacy also turns off the bed's Wi-Fi, says the app."""

    NORMAL: Final = 0
    ANTI_SNORE: Final = 1
    PRIVACY: Final = 2
    ANTI_SNORE_PRIVACY: Final = 3
    CHILD: Final = 4


AUTOMATIC: Final = {"adaptive": 2, "sleep": 4, "sleep_aid": 5}
# The bed reports sleep aid as 6. The app's screen also knows 5.
AUTOMATIC_REPORTED: Final = {
    0: "off", 1: "off", 2: "adaptive", 4: "sleep", 5: "sleep_aid", 6: "sleep_aid",
}  # fmt: skip
SEXES: Final = {"male": 1, "female": 2}
HEIGHTS: Final = range(100, 251)
WEIGHTS: Final = range(10, 251)
AGES: Final = range(1, 121)

_FIRMNESS: Final = {
    "male": (
        ((35, 45, 40, 40), (40, 50, 45, 40), (45, 55, 45, 40), (50, 60, 50, 45)),
        ((35, 50, 40, 40), (40, 55, 45, 40), (45, 60, 50, 45), (50, 65, 55, 50)),
        ((40, 55, 45, 40), (45, 60, 50, 50), (50, 65, 55, 50), (55, 70, 60, 55)),
        ((55, 70, 60, 55), (60, 75, 65, 60), (65, 80, 70, 65), (70, 85, 75, 70)),
        ((60, 75, 65, 60), (65, 80, 70, 65), (70, 85, 75, 70), (75, 90, 80, 75)),
    ),
    "female": (
        ((35, 40, 40, 40), (35, 45, 40, 40), (40, 50, 40, 40), (45, 55, 45, 40)),
        ((35, 45, 40, 40), (35, 50, 40, 40), (40, 55, 45, 40), (45, 60, 50, 45)),
        ((35, 50, 40, 40), (40, 55, 45, 45), (45, 60, 50, 45), (50, 65, 55, 50)),
        ((50, 65, 55, 50), (55, 70, 60, 55), (60, 75, 65, 60), (65, 80, 70, 65)),
        ((55, 70, 60, 55), (60, 75, 65, 60), (65, 80, 70, 65), (70, 85, 75, 70)),
    ),
}


def firmness(sex: str, weight: int, height: int) -> tuple[int, int, int, int]:
    """The app's starting firmness for an automatic mode, shoulder to leg."""
    row = sum(weight >= limit for limit in (40, 60, 70, 80))
    column = sum(height >= limit for limit in (150, 160, 170))
    return _FIRMNESS[sex][row][column]


STRENGTHS: Final = {"low": 3, "medium": 5, "high": 7}
SENSITIVITY_MAX: Final = 20
# The app's list, by label and seconds. It opens at five minutes.
DURATIONS: Final = {
    **{f"{n}_min": n * 60 for n in (*range(1, 11), 20, 30, 40, 50)},
    **{f"{n}_h": n * 3600 for n in range(1, 9)},
}
DEFAULT_SNORE: Final[codec.Snore] = (STRENGTHS["low"], 0, 300)
ALARM_SLOTS: Final = 5
TOP_UP_TIME: Final = (12, 0)

# The app's pauses: before the second part, and until it looks for the answer.
TAIL_DELAY: Final = 0.4
ANSWER_SECONDS: Final = 1.5
QUERY_TAIL_DELAY: Final = 1.5
ATTEMPTS: Final = 5
CONNECT_TIMEOUT: Final = 10.0
# Limits of this integration, not of the app.
WRITE_TIMEOUT: Final = 3.0
REPORT_WAIT: Final = 5.0
MODE_WAIT: Final = 3.0
TARGET_SECONDS: Final = 30.0
STARTUP_SECONDS: Final = 10.0


def encrypted(name: str) -> bool:
    """The app's choice of protocol by the connected name."""
    if name.startswith(("XL01", "XL02")):
        return True
    return "-" in name and "_" not in name and not name.startswith("DR")


def zones(name: str | None) -> tuple[str, ...]:
    """XG0B44 beds have two zones a side."""
    return ZONES[:2] if (name or "").startswith("XG0B44") else ZONES


def short_zones(name: str | None) -> bool:
    return name is not None and not name.startswith(PREFIX)


def snore_strengths(name: str | None) -> Mapping[str, int]:
    if (name or "").startswith(("XL03", "Z012")):
        return {"low": 3, "medium": 3, "high": 4}
    return STRENGTHS


def round_zone(value: int) -> int:
    """The app rounds a remembered level to the nearest step."""
    return (value + 2) // 5 * 5


def positions(report: tuple[int, ...], lift: Lift, *, plain: bool) -> dict[str, int | None]:
    """Axis percentages from a lift report. ``None`` is a reading nobody can trust.

    The encrypted report repeats the command's order (head, foot, head, foot) on a
    split bed. On a whole bed the app reads the head from the second value all the
    same, which in that order is the foot. When the two readings disagree the head
    is unknown, so a foot command can never move the head to the foot's position.
    """
    order = (PLAIN_REPORT if plain else ENCRYPTED_REPORT)[lift]
    found: dict[str, int | None] = {
        axis: value * LIFT_STEP if (value := report[index]) <= 20 else None
        for axis, index in order.items()
    }
    if not plain and lift is Lift.WHOLE and report[:2] == report[2:] and report[0] != report[1]:
        found["back"] = None
    return found


def command_order(report: tuple[int, ...]) -> tuple[int, int]:
    """Head and foot in the command's order, to recognise our own target."""
    return report[0] * LIFT_STEP, report[1] * LIFT_STEP


