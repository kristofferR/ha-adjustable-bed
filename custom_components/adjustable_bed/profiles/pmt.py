"""PMT (SMART CONTROL) 1.0.4 (4), ``com.ute.smartcontrol``.

Three selectable button-count recliner layouts over ``codec/octo_star2.py``:
6 buttons (backrest, footrest, combined), 4 buttons (backrest, footrest) and
2 buttons (combined upright and recline), each with a single-shot light toggle.
No presets, memory, massage or position feedback are reachable.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec.octo_star2 import Key
from ..execution import STREAM_HOLD, ExecutionCapabilities

# Scan lists any device whose lowercased local name contains one of these.
NAME_TOKENS: Final = ("da1458", "xtc")

REFRESH_MS: Final = 60
EXECUTION: Final[ExecutionCapabilities] = STREAM_HOLD
DEFAULT_LAYOUT: Final = "6"

type KeyPair = tuple[Key, Key]
# Reachable recliner icons map 0x06/0x09 to backrest upright/recline,
# 0x07/0x04 to footrest extend/retract, and 0x27/0x28 to combined upright/recline.
_BACK: Final[KeyPair] = (Key.BACK_UP, Key.BACK_DOWN)
_LEGS: Final[KeyPair] = (Key.LEGS_DOWN, Key.LEGS_UP)
_BACK_LEGS: Final[KeyPair] = (Key.BACK_LEGS_UP, Key.BACK_LEGS_DOWN)


@dataclass(frozen=True, slots=True)
class Layout:
    """One selectable PMT button-count screen."""

    label: str
    motors: Mapping[str, KeyPair]
    motor_count: int


LAYOUTS: Final[dict[str, Layout]] = {
    "6": Layout(
        "6 buttons (back, footrest, combined)",
        {"back": _BACK, "legs": _LEGS, "back_legs": _BACK_LEGS},
        motor_count=2,
    ),
    "4": Layout(
        "4 buttons (back and footrest)",
        {"back": _BACK, "legs": _LEGS},
        motor_count=2,
    ),
    "2": Layout(
        "2 buttons (combined upright and recline)",
        {"back_legs": _BACK_LEGS},
        motor_count=1,
    ),
}


def matches_name(name: str | None) -> bool:
    lowered = (name or "").lower()
    return any(token in lowered for token in NAME_TOKENS)
