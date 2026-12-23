"""CHEERS Smart Bed and 5-Star Mattress storage platform routes."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec.ascii_io import Direction
from ..const import BED_TYPE_CHEERS_SMART_BED
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from .cheers_receivers import MATTRESS_EXACT_NAME, MATTRESS_NAME_PREFIXES

APP_NAME: Final = "CHEERS Smart Bed (芝华仕智能床)"
SERVICE_UUID: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
WRITE_UUID: Final = "0000fff3-0000-1000-8000-00805f9b34fb"

STORAGE_101: Final = "storage_101"
# Two store listings share the name; 1.0.1 is the older one.
APP_LABEL: Final = f"{APP_NAME} app"
APP_NAME_101: Final = f"{APP_NAME} app (older)"
STORAGE_101_UNIQUE_PREFIX: Final = "MANWAH"
FIVE_STAR: Final = "five_star"
FIVE_STAR_LABEL: Final = "CHEERS 5-Star Mattress (芝华仕5星床垫)"
STORAGE_APPS: Final = {STORAGE_101: APP_NAME_101, FIVE_STAR: FIVE_STAR_LABEL}

STORAGE_PLATFORM: Final = "storage_platform"
BED_MOVEMENT: Final = "bed_movement"
MOVING_PARTS: Final = {
    STORAGE_PLATFORM: "Storage platform (lifts the whole mattress)",
    BED_MOVEMENT: "Bed movement (Up and Down as shown in the app)",
}

HOLD_LIMIT_MS: Final = LATCHED_HOLD_CEILING_MS
EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=HOLD_LIMIT_MS)
# HA's cover tap holds the output briefly. The app uses the user's touch duration.
TAP_MS: Final = 250
RELEASE_DELAY_MS: Final = 100
PRESS_DELAY_MS: Final[dict[Direction, int | None]] = {"up": 100, "down": None}


@dataclass(frozen=True, slots=True)
class Profile:
    press_delay_ms: Mapping[Direction, int | None]
    initialize_delay_ms: int | None = None


# In every app a saved bed waits 200 ms after connecting, then req1 waits a second and
# unlocks the bed. Smart Bed 1.3.0 and 5-Star Mattress are the same program.
SAVED_INITIALIZE_MS: Final = 200 + 1000
DEFAULT: Final = Profile(PRESS_DELAY_MS, initialize_delay_ms=SAVED_INITIALIZE_MS)
AUTHENTICATED_STORAGE: Final = Profile(
    {"up": 0, "down": 0}, initialize_delay_ms=SAVED_INITIALIZE_MS
)
ADD_CONNECT_MS: Final = 500
ADD_INITIALIZE_MS: Final = 100 + 1200
MISSING_HISTORY_MS: Final = 100


def is_five_star(bed_type: object, variant: object) -> bool:
    return bed_type == BED_TYPE_CHEERS_SMART_BED and variant == FIVE_STAR


def five_star_name(name: object) -> bool:
    """The Add picker checks the device name. Saved addresses need no name."""
    return isinstance(name, str) and (
        name == MATTRESS_EXACT_NAME or name.startswith(MATTRESS_NAME_PREFIXES)
    )


def picker_name(name: str) -> bool:
    """Weak family hint including the older Smart Bed app's extra prefix."""
    return five_star_name(name) or name.startswith(STORAGE_101_UNIQUE_PREFIX)
