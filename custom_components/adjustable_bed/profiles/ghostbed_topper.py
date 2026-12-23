"""GhostBed - Massage Topper 1.0.3 (2): one heated vibration topper, one layout."""

from __future__ import annotations

from typing import Final

from ..codec.ghostbed_topper import Key

# The app accepts any Bluetooth name that contains this, in this case.
NAME: Final = "massage-topper"

# Each program's key, and the number a status gives it.
PROGRAMS: Final = {
    "sleep": (Key.SLEEP, 1),
    "stretch": (Key.STRETCH, 2),
    "wave": (Key.WAVE, 3),
    "shoulder_back": (Key.SHOULDER_BACK, 4),
    "thigh_lumbar": (Key.THIGH_LUMBAR, 5),
    "legs": (Key.LEGS, 6),
    "meditate": (Key.MEDITATE, 7),
}
PROGRAM_NAMES: Final = {mode: name for name, (_key, mode) in PROGRAMS.items()}
VIBRATION: Final = (0, 1, 2, 3)
INTENSITY: Final = (1, 2, 3)
# Minutes by the number a status gives them.
TIMER: Final = {2: 10, 4: 20, 6: 30}

CONNECT_TIMEOUT: Final = 10.0
WRITE_GAP: Final = 0.2
# The app asks every second while its screen is open. A slower refresh keeps
# Home Assistant current without filling the link.
POLL_SECONDS: Final = 5.0
# Limits of this integration. The app never checks that a key had an effect.
WRITE_TIMEOUT: Final = 3.0
REPLY_SECONDS: Final = 1.0
REPLY_ATTEMPTS: Final = 3


def timer_value(minutes: int) -> int:
    return next(value for value, duration in TIMER.items() if duration == minutes)


def presses(values: int) -> int:
    """Enough steps to reach any of ``values``, whether the topper wraps or turns back."""
    return 2 * (values - 1)
