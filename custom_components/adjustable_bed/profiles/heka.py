"""HEKA 4.0.9 receiver choices and command schedules."""

from dataclasses import dataclass
from typing import Final

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
IO: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
BASES: Final = {
    "l3": {"back": 10, "legs": 11},
    "l5": {"back": 10, "legs": 11, "lumbar": 9},
    "l7": {"head": 9, "back": 10, "legs": 11, "lumbar": 12},
}
AXES: Final = {"head": (1, 45), "back": (2, 60), "legs": (3, 40), "lumbar": (4, 45)}
# The app stops a motor 2 degrees short of these picker values.
SHORT_OF_END: Final = {("head", 45): 43, ("back", 60): 58, ("lumbar", 40): 38}
SPEED: Final = 100
TIMERS: Final = (10, 20, 30)
# Degrees in transmission order, including axes absent from smaller manual pickers.
PROGRAMS: Final = {
    "Relax": ((1, 0), (2, 15), (3, 10), (4, 0)),
    "Reading": ((2, 43), (3, 18), (1, 0), (4, 0)),
    "Anti-snore": ((2, 10), (1, 0), (3, 0), (4, 0)),
    "Yoga": ((2, 30), (3, 35), (1, 0), (4, 0)),
    "Zero gravity": ((2, 15), (3, 40), (1, 0), (4, 0)),
    "Movie": ((2, 55), (3, 30), (1, 0), (4, 0)),
    "Leisure": ((2, 45), (3, 20), (1, 0), (4, 0)),
    "Rest": ((2, 10), (1, 0), (3, 0), (4, 0)),
    "Game": ((2, 55), (3, 10), (1, 0), (4, 0)),
    "Empty": ((2, 20), (3, 5), (1, 0), (4, 0)),
    "Health": ((2, 10), (3, 15), (1, 0), (4, 0)),
    "Assist": ((2, 58), (1, 0), (3, 0), (4, 0)),
    "Comfort": ((3, 25), (1, 0), (2, 0), (4, 0)),
}
PROGRAM_FREQUENCY: Final = {"Relax": 1, "Leisure": 1, "Health": 2}
FIXED: Final = {"Sleep": ("sleep_aid", 400), "Flat": ("flat", 800), "Memory": ("memory_1", 400)}


def steps(name: str) -> tuple[tuple[int, int, int], ...]:
    start = 600 if name in PROGRAM_FREQUENCY else 400
    return tuple(
        (1200 if name == "Anti-snore" and axis == 4 else start + i * 200, axis, angle)
        for i, (axis, angle) in enumerate(PROGRAMS[name])
    )


PRIMARY: Final = ("al", "ar", "am", "as", "asl", "asr", "ac")
SECONDARY: Final = ("al", "ar", "am", "as")
BOUND_ONLY: Final = ("ai", "ail", "air", "ais", "atl", "atr", "ats")
CHOICES: Final = {
    **{key: f"{key.upper()} electric base" for key in BASES},
    **{key: f"{key.upper()} mattress" for key in PRIMARY},
    **{f"{key}_secondary": f"{key.upper()} mattress (second connection)" for key in SECONDARY},
    **{key: f"{key.upper()} mattress (sleep reports only)" for key in BOUND_ONLY},
}
COLUMN_IDS: Final = frozenset(
    {
        "CB1B11E38097",
        "C237EC8939B1",
        "F102F348DAF7",
        "C3C29E9678A2",
        "C3A12FD57623",
        "E1C1B53F3EE2",
    }
)


def advertised(name: str) -> str | None:
    token, dash, _ = name.strip().partition("-")
    model = token.strip().lower()
    if model in BASES:
        return model if dash and name.startswith(model.upper() + "-") else None
    return model if model in (*PRIMARY, *BOUND_ONLY) else None


def home_address(address: str) -> str:
    digits = address.replace(":", "").replace("-", "").replace(" ", "").upper()
    return digits if len(digits) == 12 else address


def binding_address(address: str) -> str:
    return address.strip().replace(":", "").replace("：", "").upper()


@dataclass(frozen=True, slots=True)
class Mattress:
    model: str
    secondary: bool

    @property
    def shared(self) -> bool:
        return not self.secondary and self.model in ("am", "as")

    @property
    def ordinary(self) -> bool:
        return self.model in (SECONDARY if self.secondary else PRIMARY)

    @property
    def version_side(self) -> int:
        return int(self.model.endswith("r"))

    def work_side(self, tab: int, *, write: bool) -> int:
        return int(not self.secondary and tab == 0 and (not write or self.shared))


@dataclass(frozen=True, slots=True)
class Firmware:
    major: int
    middle: int
    patch: int

    @property
    def minor(self) -> int:
        return int(f"{self.middle}{self.patch}")

    @property
    def v7(self) -> bool:
        return self.major == 48

    @property
    def binding(self) -> bool:
        return self.v7 and self.minor > 74

    @property
    def waist(self) -> bool:
        return self.v7 and self.minor > 68

    def eligible(self, minimum: int) -> bool:
        return (
            2 <= self.major <= 4 or 6 <= self.major <= 8 or 14 <= self.major <= 50
        ) and self.minor >= minimum

    def temperature(self, model: str) -> bool:
        return (
            model in ("al", "ar", "am")
            and self.major not in (1, 5, 9, 10, 11, 12, 13)
            and self.major <= 50
            and self.minor > 32
        )

    def mode(self, model: str, tab: int) -> tuple[bool, int]:
        """Whether to use the dedicated query, and which selector it takes."""
        modern = self.major in (27, 28, 29, 31, 32) or self.minor > 56
        return modern or model in ("as", "asl", "ac", "asr"), int(
            tab == 0 and (modern or model in ("as", "am"))
        )

    def __str__(self) -> str:
        return f"{self.major}.{self.middle}.{self.patch}"


POSTURES: Final = (4, 1, 2, 3)

# Minimum/maximum height (cm) and rounded BMI by age in years.
CHILD_RANGES: Final = {
    0: (
        (40, 90, 8, 25),
        (40, 100, 9, 25),
        (70, 110, 9, 25),
        (80, 115, 9, 25),
        (85, 120, 9, 25),
        (95, 130, 9, 25),
        (100, 135, 9, 25),
        (105, 145, 9, 25),
        (110, 150, 9, 25),
        (115, 160, 9, 30),
        (120, 165, 9, 30),
        (125, 170, 9, 30),
        (130, 170, 9, 30),
        (135, 175, 10, 35),
        (140, 195, 11, 35),
        (145, 195, 11, 35),
        (145, 195, 12, 40),
        (145, 195, 12, 40),
        (145, 195, 12, 40),
        (145, 195, 12, 40),
    ),
    1: (
        (40, 90, 8, 25),
        (40, 100, 9, 25),
        (65, 100, 9, 25),
        (80, 115, 9, 25),
        (85, 125, 9, 25),
        (95, 130, 9, 25),
        (100, 135, 9, 25),
        (105, 145, 9, 25),
        (110, 150, 9, 25),
        (115, 155, 9, 30),
        (120, 160, 9, 30),
        (125, 170, 9, 30),
        (130, 195, 9, 30),
        (135, 195, 10, 35),
        (140, 195, 11, 35),
        (150, 195, 11, 35),
        (155, 195, 12, 40),
        (155, 195, 12, 40),
        (155, 195, 12, 40),
        (155, 195, 12, 40),
        (155, 195, 12, 40),
        (155, 195, 12, 40),
    ),
}
