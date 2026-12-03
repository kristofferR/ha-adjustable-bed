"""The ordinary CHEERS Smart Bed app route (uni.UNIEBB7B09)."""

from typing import Final

from ..codec.cheers_smart_bed import Direction
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

APP_NAME: Final = "CHEERS Smart Bed (芝华仕智能床)"
NAME_PREFIXES: Final = ("MW-ZNC", "E104-B")
EXACT_NAME: Final = "012"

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
