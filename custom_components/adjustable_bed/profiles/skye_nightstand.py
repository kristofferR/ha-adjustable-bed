"""Skye Nightstand 1.19 (1), com.skye.Reverie."""

from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from ..execution import ExecutionCapabilities
from .reverie_iphone import Receiver, Travel

if TYPE_CHECKING:
    from ..paired_coordinator import BedChild


@dataclass(slots=True)
class PairCommand:
    """The iPhone shares a counter across matching receivers in one fan-out."""

    receivers: tuple[BedChild, ...]
    both: bool
    raw: dict[str, int] = field(default_factory=dict)
    next_step: dict[tuple[str, str], int] = field(default_factory=dict)


PAIR_COMMAND: Final = ContextVar[PairCommand | None]("skye_pair_command", default=None)

LABEL: Final = "Skye Nightstand app (iPhone)"
OLD: Final = Receiver("108", old=True)
NEW: Final = Receiver("108")
DIRECT: Final = Receiver("110", massage_step=6)
RECEIVERS: Final = {
    "Reverie": OLD,
    "RPLC": NEW,
    "RPLC_115": NEW,
    "RevPLB": DIRECT,
    "RevPLC": DIRECT,
}
VERSION_SERVICE: Final = "00001530-1212-efde-1523-785feabcd123"
FIRMWARE: Final = "00001534-1212-efde-1523-785feabcd123"
DIRECTIONS: Final = ("1021", "1022", "1020")
POSITIONS: Final = ("1041", "1042", "1040")
ZONES: Final = {"head": "1061", "foot": "1060"}
ROLES: Final = (
    *DIRECTIONS,
    "1023",
    *POSITIONS,
    "1043",
    *ZONES.values(),
    "1080",
    "10a0",
    "10b0",
    "10c0",
    "10d0",
    "10e0",
)
LAYOUTS: Final = ("lumbar", "pillow", "tilt")
TRAVEL_108: Final = Travel(26, 18, shortest_s=2)
TRAVEL_110: Final = Travel(20, 20)
TIMED_FIRMWARE: Final = (1, 0)
FIRST_SLOT: Final = 12
SLOTS: Final = 128 - FIRST_SLOT  # Encoding limit only.
FULL_BODY: Final = 5
IDENTIFY_SECONDS: Final = 2
IDENTIFY_FOOT: Final = 0x32
MASSAGE_TIMERS: Final = (10, 15, 20, 25, 30)


@dataclass(frozen=True, slots=True)
class SkyeProfile:
    """The app has two massage panels. Only the slower one refreshes after a slider."""

    repeat_seconds: float
    refresh_slider: bool
    execution: ExecutionCapabilities = ExecutionCapabilities(hold="latched")


DEFAULT: Final = "controller"
PANELS: Final = {"controller": SkyeProfile(0.5, True), "view": SkyeProfile(0.25, False)}
CHOICES: Final = {
    "controller": "Massage steps every ½ second",
    "view": "Massage steps every ¼ second",
}


def step(raw: int, *, up: bool) -> int | None:
    """A relative press changes the reported byte, even between slider levels."""
    if (up and raw >= 55) or (not up and raw <= 0):
        return None
    return max(0, raw + (DIRECT.massage_step if up else -DIRECT.massage_step))


def brightness(saved: int, target: int) -> int:
    """One 50 ms tick. A small downward change overshoots, then comes back up."""
    return min(target, saved + 3) if target >= saved else max(0, saved - 3)
