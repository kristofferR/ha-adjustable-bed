"""莫克星球 (Mok Planet) 1.0.1 with its only bed, the SDC100."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from ..codec import mok_planet as codec
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

# The bed advertises only its serial number, SDC and ten letters or digits. It starts
# where a company ID belongs, so scanners report "SD" as company 0x4453 and the rest as data.
COMPANY: Final = int.from_bytes(b"SD", "little")
DATA_START: Final = b"C"
_SERIAL_REST: Final = re.compile(DATA_START + rb"[0-9A-Za-z]{10}")

# The app writes a movement once and STOP on release, without a refresh or time limit.
EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)
# Home Assistant's own lengths: the app has only held buttons, and leaves the
# demonstration running until it is stopped or its page is closed.
TAP_MS: Final = 1000
ANTI_SNORE_DEMO_MS: Final = 30_000

PLACES: Final = {"back": codec.BACK, "legs": codec.LEGS}
MOVEMENTS: Final = {
    f"{motor}_{direction}": (place, direction == "up")
    for motor, place in PLACES.items()
    for direction in ("up", "down")
}
# Our name for each mode and its key. The app calls "comfort" Chronic Disease.
MODES: Final = {
    "reading": 20, "comfort": 21, "flat": 22, "sit_up": 23, "sleep_aid": 24, "stretch": 25,
}


def matches(manufacturer_data: Mapping[int, bytes]) -> bool:
    """Whether an advertisement carries the bed's serial number."""
    return _SERIAL_REST.match(manufacturer_data.get(COMPANY, b"")) is not None
