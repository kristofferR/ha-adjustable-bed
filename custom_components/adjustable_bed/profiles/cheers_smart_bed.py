"""The ordinary CHEERS Smart Bed storage platform routes."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec.ascii_io import Direction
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


DEFAULT: Final = Profile(PRESS_DELAY_MS)
AUTHENTICATED_STORAGE: Final = Profile({"up": 0, "down": 0}, initialize_delay_ms=1000)


def picker_name(name: str) -> bool:
    """Match a case-sensitive picker name from either app."""
    return name == MATTRESS_EXACT_NAME or name.startswith(
        (*MATTRESS_NAME_PREFIXES, STORAGE_101_UNIQUE_PREFIX)
    )
