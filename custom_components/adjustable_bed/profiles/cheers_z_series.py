"""芝华仕智能床Z系 (CHEERS smart bed, Z series) 1.0.2 (3).

Five remotes over the HHC ``$#`` binary frame of ``codec/motomotion.py``. The
app reads the remote from the Bluetooth name and offers no other choice.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..execution import STREAM_HOLD, ExecutionCapabilities

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"

# The scan lists a name containing RMT; CZJM then selects the full remote. Both
# are case-sensitive.
NAME_TOKEN: Final = "RMT"
FULL_REMOTE_TOKEN: Final = "CZJM"

EXECUTION: Final[ExecutionCapabilities] = STREAM_HOLD
# One interval serves held keys, the release pair, presets and the light prelude.
INTERVAL_MS: Final = 100
# A shorter press of a held button in the card is a tap.
TAP_MS: Final = 500
RELEASE_SENDS: Final = 2
PRESET_SENDS: Final = 3

STOP: Final = 0x0000
FLAT: Final = 0x5555
# Sent before every massage and light key. The app does not say what it does.
PRELUDE: Final = 0x8101
LIGHT: Final = 0x80FA
MASSAGE_HEAD: Final = 0x80FE
MASSAGE_FOOT: Final = 0x80FF
MASSAGE_OFF: Final = 0x8100
PRESETS: Final = {"anti_snore": 0x800B, "tv": 0x800C, "zero_g": 0x800D}
MEMORY_RECALL: Final = (0x8009, 0x800A)
MEMORY_SAVE: Final = (0x811A, 0x811B)

type Pair = tuple[int, int]
_BACK: Final[Pair] = (0x0002, 0x0001)
_LEGS: Final[Pair] = (0x0008, 0x0004)
_TWO_MOTORS: Final[Mapping[str, Pair]] = {
    "back": _BACK, "legs": _LEGS, "all_motors": (0x00AA, 0x0055),
}


@dataclass(frozen=True, slots=True)
class Remote:
    """One remote layout. ``motors`` maps each axis to its up and down code."""

    label: str
    motors: Mapping[str, Pair]
    presets: bool = False
    massage: bool = False
    memory: bool = True
    light: bool = True

    @property
    def motor_count(self) -> int:
        return len(self.motors) - 1  # all_motors is no motor of its own.


_THREE_MOTORS: Final[Mapping[str, Pair]] = {"head": (0x0020, 0x0010), **_TWO_MOTORS}
REMOTES: Final[dict[str, Remote]] = {
    "Z007": Remote(
        "Z007 (head and foot)",
        # The small remote calls the back and legs keys head and foot.
        {"head": _BACK, "feet": _LEGS, "all_motors": (0x000A, 0x0005)},
        memory=False, light=False,
    ),
    "Z008-A": Remote("Z008-A (back and legs, with presets)", _TWO_MOTORS, presets=True),
    "Z008-B": Remote("Z008-B (back and legs, with massage)", _TWO_MOTORS, massage=True),
    "Z009-A": Remote("Z009-A (head, back and legs, with presets)", _THREE_MOTORS, presets=True),
    "Z009-B": Remote("Z009-B (head, back and legs, with massage)", _THREE_MOTORS, massage=True),
}
BY_LAST_CHARACTER: Final = {"0": "Z008-A", "1": "Z008-B", "8": "Z009-A", "9": "Z009-B"}


def remote_from_name(name: str | None) -> str | None:
    """The remote the app opens for a Bluetooth name, or None when it lists no such bed."""
    if not name or NAME_TOKEN not in name:
        return None
    if FULL_REMOTE_TOKEN not in name:
        return "Z007"
    return BY_LAST_CHARACTER.get(name[-1], "Z009-A")
