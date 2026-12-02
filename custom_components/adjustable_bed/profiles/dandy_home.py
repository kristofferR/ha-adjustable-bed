"""The DANDY HOME 1.0.50 Android app's ordinary controls."""

from typing import Final

from ..execution import ExecutionCapabilities

MOVEMENT: Final = {"back": (0x01, 0x02), "legs": (0x04, 0x08)}
PRESETS: Final = {
    "flat": 0x08000000,
    "zero_g": 0x1000,
    "snooze": 0x8000,
    "memory_1": 0x2000,
    "memory_2": 0x00040000,
    "memory_3": 0x00010000,
}
STOP: Final = 0
REFRESH_S: Final = 0.300
STOP_OFFSETS_S: Final = (0.0, 0.060, 0.150)
RECALL_MAX_S: Final = 1.500
RECALL_WRITES: Final = 3
EXECUTION: Final = ExecutionCapabilities(
    hold="stream", concurrent=frozenset(f"motor:{axis}" for axis in MOVEMENT)
)


def confirmed_address(address: object, confirmed: object) -> bool:
    """Keep the owner's confirmation attached to the selected receiver."""
    return (
        isinstance(address, str)
        and bool(address)
        and isinstance(confirmed, str)
        and address.casefold() == confirmed.casefold()
    )
