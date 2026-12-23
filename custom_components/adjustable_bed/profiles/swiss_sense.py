"""Spirit Adaptix / Swiss Sense 2.070601.18.20 (5) and OCTO-Intelligent Home 1.1.3 (13).

Three brand apps sharing the same seven keys, scan rule and receiver session over
``codec/octo_star2.py``. None offers presets, memory, massage or position feedback.
"""

from dataclasses import dataclass
from typing import Final

from ..codec.octo_star2 import Key
from ..execution import STREAM_HOLD, ExecutionCapabilities

# All three apps list a device whose lowercased name contains one of these.
NAME_TOKENS: Final = ("da1458", "xtc")
NOTIFY: Final = "00005a33-0000-1000-8000-00805f9b34fb"
FIRMWARE_CHAR: Final = "00002a26-0000-1000-8000-00805f9b34fb"
# Ending the session writes this to every characteristic of Immediate Alert.
ALERT_SERVICE: Final = "00001802-0000-1000-8000-00805f9b34fb"
DISCONNECT_ALERT: Final = b"\x04"

REFRESH_MS: Final = 60
# A shorter press of the light button in the card is a tap, which sends one frame.
TAP_MS: Final = 500
EXECUTION: Final[ExecutionCapabilities] = STREAM_HOLD

MOTORS: Final[dict[str, tuple[Key, Key]]] = {
    "back": (Key.BACK_UP, Key.BACK_DOWN),
    "legs": (Key.LEGS_UP, Key.LEGS_DOWN),
    "back_legs": (Key.BACK_LEGS_UP, Key.BACK_LEGS_DOWN),
}


@dataclass(frozen=True, slots=True)
class Profile:
    """App-specific behavior over the shared Octo Star2 receiver session."""

    refresh_ms: int
    light_hold_tap_ms: int | None = None
    read_firmware: bool = False


SWISS_SENSE: Final = Profile(
    refresh_ms=REFRESH_MS,
    light_hold_tap_ms=TAP_MS,
    read_firmware=False,
)
OCTO_INTELLIGENT_HOME: Final = Profile(
    refresh_ms=100,
    light_hold_tap_ms=None,
    read_firmware=True,
)


def matches_name(name: str | None) -> bool:
    lowered = (name or "").lower()
    return any(token in lowered for token in NAME_TOKENS)
