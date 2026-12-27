"""Purple Powerbase 2.26 (1) for iPhone, ``com.purpleV2.Reverie``."""

from dataclasses import dataclass
from typing import Final, Literal, NamedTuple

LABEL: Final = "Purple Powerbase app (Purple Power Base by Reverie, iPhone)"

type Module = Literal["108", "110"]


@dataclass(frozen=True, slots=True)
class Receiver:
    """What the app reads from a bed's exact Bluetooth name."""

    module: Module
    massage_step: int = 1
    # The older 108 module sends a shorter status and stores no alarm.
    old: bool = False


RECEIVERS: Final[dict[str, Receiver]] = {
    "Reverie": Receiver("108", old=True),
    "RPLC": Receiver("108"),
    "RPLC_115": Receiver("108"),
    "RevPLC": Receiver("110", 6),
    "RevPLB": Receiver("110", 6),
    "RevCB_A1": Receiver("110", 4),
    "RevCB_A2": Receiver("110", 4),
    "RevCB_C1": Receiver("110", 4),
    "RevCB_C2": Receiver("110", 4),
    "RevCB_E1": Receiver("110", 4),
    "RevCB_E2": Receiver("110", 4),
    "Rev_IOT": Receiver("110", 4),
}
# The connected service settles the module; these are then the app's rules for any other name.
DEFAULT_RECEIVERS: Final[dict[Module, Receiver]] = {
    "108": Receiver("108"),
    "110": Receiver("110", 4),
}
# Other apps answer to the plain "Reverie", so only these names suggest a bed on their own.
SPECIFIC_NAMES: Final = tuple(name for name in RECEIVERS if name != "Reverie")


@dataclass(frozen=True, slots=True)
class Base:
    """What the app shows for a base picked in the profile. All have head, foot and Flat."""

    comfort: bool = True
    massage: bool = True
    third_motor: Literal["lumbar", "tilt", "pillow"] | None = None


_PLAIN: Final = Base(comfort=False, massage=False)
_NO_MASSAGE: Final = Base(massage=False)
_MASSAGE: Final = Base()
_LUMBAR: Final = Base(third_motor="lumbar")
_TILT: Final = Base(third_motor="tilt")
_PILLOW: Final = Base(third_motor="pillow")

# In the app's order. A later login shows Skye 300, 500 and 800, Oasis 2.0 and Purple Power
# Base with Lumbar and massage: its second table lacks their names. These are the picked rows.
BASES: Final[dict[str, Base]] = {
    "3E": _PLAIN,
    "3E Low Pro": _PLAIN,
    "3ET": _NO_MASSAGE,
    "3EW": _PLAIN,
    "3EM": _PLAIN,
    "3EMT": _NO_MASSAGE,
    "4M": _MASSAGE,
    "4M Low Pro": _MASSAGE,
    "4MM": _MASSAGE,
    "6S": _MASSAGE,
    "7T": _MASSAGE,
    "7HT": _PILLOW,
    "8X": _MASSAGE,
    "8T": _LUMBAR,
    "9T": _LUMBAR,
    "5D": _MASSAGE,
    "7S": _MASSAGE,
    "8Q": _MASSAGE,
    "O300": _PLAIN,
    "O300T": _NO_MASSAGE,
    "O350LP": _PLAIN,
    "O400": _MASSAGE,
    "R350LP": _NO_MASSAGE,
    "R400": _MASSAGE,
    "R450": _MASSAGE,
    "R450HT": _PILLOW,
    "R550": _MASSAGE,
    "R550L": _LUMBAR,
    "R650": _TILT,
    "Skye 300": _NO_MASSAGE,
    "Skye 500": _MASSAGE,
    "Skye 800": _PILLOW,
    "Oasis 2.0": _MASSAGE,
    "Purple Power Base": _MASSAGE,
    "Other": _LUMBAR,
}
DEFAULT_BASE: Final = "Purple Power Base"
BASE_CHOICES: Final[dict[str, str]] = {
    DEFAULT_BASE: DEFAULT_BASE,
    **{base: base for base in BASES if base != DEFAULT_BASE},
}


class Setting(NamedTuple):
    """A comfort setting: raw 0-100 positions and massage levels 0-10."""

    head: int
    foot: int
    third: int
    head_massage: int | None = 0
    foot_massage: int | None = 0


TILT_LEVEL: Final = 36
# A Tilt base goes to these positions instead of using the preset commands.
TILT_FLAT: Final = Setting(0, 0, TILT_LEVEL)
TILT_ANTI_SNORE: Final = Setting(12, 0, TILT_LEVEL)
TILT_ZERO_G: Final = Setting(32, 71, TILT_LEVEL)

FULL_BODY_LEVEL: Final = 5
MASSAGE_GAP_S: Final = 0.3
TEST_S: Final = 2.0

# Alarms fill the 110 module's slots from this one, up to the last its command can name.
ALARM_FIRST_SLOT: Final = 12
ALARM_SLOTS: Final = 0x7F - ALARM_FIRST_SLOT + 1

# This 110 firmware has no combined comfort command, so the phone times each part.
TIMED_FIRMWARE: Final = (1, 0)


@dataclass(frozen=True, slots=True)
class Travel:
    """How long the app allows the head and foot for a move."""

    head_s: float
    foot_s: float
    shortest_s: float = 0.0

    def seconds(self, current: tuple[int | None, int | None], target: tuple[int, int]) -> tuple[float, float]:
        """Return the head and foot time; an unknown position counts as the far end."""

        def one(now: int | None, to: int, span: float, full: float) -> float:
            distance = max(to, 100 - to) if now is None else abs(now - to)
            return max(distance / span * full, self.shortest_s) if distance else 0.0

        return (
            one(current[0], target[0], 75.0, self.head_s),
            one(current[1], target[1], 80.0, self.foot_s),
        )


TRAVEL_108: Final = Travel(26.0, 18.0, shortest_s=2.0)
TRAVEL_110: Final = Travel(20.0, 20.0)
