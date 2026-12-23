"""Smart Bed, MLS Sleep and 瑞梦思Sleep: receivers, sides and what each app offers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from ..codec.glamour import SIDED_VERSION, VERSION
from ..const import (
    BED_TYPE_GLAMOUR_SMART_BED,
    BED_TYPE_MLS_SLEEP,
    BED_TYPE_RUIMENGSI_SLEEP,
)

SIDES: Final = ("left", "right")
RANGES: Final = ("small", "medium", "large")
SPEEDS: Final = ("very_slow", "slow", "moderate")
FEELS: Final = ("soft", "strong")
MODES: Final = (
    "ordinary",
    "smart",
    "neck",
    "breathing",
    "lumbar",
    "shoulder",
    "manual_whole",
    "manual_zones",
    "personal",
    "showroom",
)
# Limits in seconds for the check's first part and its three measurements.
CHECK_START: Final = 15
CHECK_LIMITS: Final = (600, 300, 300)
ACTIVATION_WAIT: Final = 15
CALIBRATION_WAIT: Final = 10
# The app repeats the feel change every second without a limit.
FEEL_ATTEMPTS: Final = 30


@dataclass(frozen=True, slots=True)
class Receiver:
    """One Bluetooth receiver of a bed, as the app uses it."""

    label: str
    # Side byte of its version request and of the check's mode request.
    side: int
    # Sides whose mode this link reads and sets.
    modes: tuple[int, ...]
    # The first link also sets the clock and answers pushes.
    first: bool = True


@dataclass(frozen=True, slots=True)
class App:
    label: str
    receivers: dict[str, Receiver]
    # Advertised name rule, and the receiver each match selects.
    names: re.Pattern[str]
    version_head: bytes
    # One receiver serves both sides, which can become a device each.
    one_receiver: bool = False
    # The Smart Bed app refuses newer firmware.
    newest_major: int | None = None
    # Offers the adjustment range and speed, and sensor calibration on its own.
    tuning: bool = False
    activation: bool = False
    # A failed activation is withdrawn.
    undo_activation: bool = False
    # "probed" asks the mattress whether it can switch without a firmware download.
    feel: Literal["probed", "direct"] | None = None
    # The check also reads fault history and is ended when interrupted.
    full_check: bool = False
    # Both links answer pushes, not only the first.
    both_answer: bool = False
    # Startup requests before the app gives up on a silent receiver.
    attempts: int = 1
    timeout: float = 2

    def receiver(self, name: str | None) -> str | None:
        match = self.names.match(name or "")
        return ("right" if match[1].endswith("R") else "left") if match else None


APPS: Final[dict[str, App]] = {
    BED_TYPE_GLAMOUR_SMART_BED: App(
        "Smart Bed",
        {
            "left": Receiver("Left (name starts with ATL, AIL or AL)", 0, (0, 1)),
            "right": Receiver("Right (name starts with ATR, AIR or AR)", 1, (0, 1)),
        },
        re.compile(r"(A[TI]?[LR])"),
        SIDED_VERSION,
        one_receiver=True,
        newest_major=1,
        tuning=True,
        attempts=5,
    ),
    BED_TYPE_MLS_SLEEP: App(
        "MLS Sleep",
        {
            "left": Receiver("Left (name starts with ML)", 0, (0, 1)),
            "right": Receiver("Right (name starts with MR)", 1, (), first=False),
        },
        re.compile(r"(M[LR])"),
        VERSION,
        activation=True,
        feel="probed",
        full_check=True,
        both_answer=True,
    ),
    BED_TYPE_RUIMENGSI_SLEEP: App(
        "瑞梦思Sleep",
        {
            "left": Receiver("Left mattress on its own (L-)", 0, (0,)),
            "right": Receiver("Right mattress on its own (R-)", 0, (1,)),
            "left_pair": Receiver("Left mattress of two (L-)", 0, (0, 1)),
            "right_pair": Receiver("Right mattress of two (R-)", 1, (), first=False),
        },
        re.compile(r"([LR])-"),
        VERSION,
        activation=True,
        undo_activation=True,
        feel="direct",
        full_check=True,
        attempts=5,
        timeout=1,
    ),
}


def choices(bed_type: str) -> dict[str, str]:
    return {key: receiver.label for key, receiver in APPS[bed_type].receivers.items()}


@dataclass(frozen=True, slots=True)
class Firmware:
    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    @property
    def feel(self) -> str:
        """Even firmware is soft, odd is strong."""
        return FEELS[self.patch % 2]

    @property
    def needs_update(self) -> bool:
        """瑞梦思Sleep updates firmware below x.4.3 before it switches the feel."""
        return int(f"{self.minor}{self.patch}") < 43
