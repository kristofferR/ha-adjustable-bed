"""LP Comfort 1.16.0, Prodigy HF (signed product 10000 catalog)."""

from collections.abc import Mapping
from typing import Final

from ..codec.leggett_gen2 import LeggettGen2Commands as Gen2
from ..const import LEGGETT_GEN2_READ_CHAR_UUID, LEGGETT_GEN2_WRITE_CHAR_UUID
from ..execution import ExecutionCapabilities

WRITE: Final = LEGGETT_GEN2_WRITE_CHAR_UUID
ACK: Final = "45e25102-3171-4cfc-ae89-1d83cf8d8071"
STATE: Final = LEGGETT_GEN2_READ_CHAR_UUID

PRODUCT_ID: Final = 10000
NAME_PART: Final = "Smart Bed"
EXECUTION: Final = ExecutionCapabilities(hold="stream")
MOTION_INTERVAL_MS: Final = 250
# Home Assistant uses a finite gesture for a tap. Held gestures use the lease.
TAP_REFRESHES: Final = 4
MOVEMENT: Final = {
    "back_up": Gen2.MOTOR_HEAD_UP,
    "back_down": Gen2.MOTOR_HEAD_DOWN,
    "legs_up": Gen2.MOTOR_FEET_UP,
    "legs_down": Gen2.MOTOR_FEET_DOWN,
}
RELEASE: Final = Gen2.motor_move(stop="0123")
HEARTBEAT: Final = b"HBEAT"
SNORE_SAVE: Final = b"SNPOS 0"
MEMORIES: Final = (
    ("Unwind", Gen2.PRESET_UNWIND, Gen2.PROGRAM_UNWIND),
    ("Sleep", Gen2.PRESET_SLEEP, Gen2.PROGRAM_SLEEP),
    ("Wake up", Gen2.PRESET_WAKE_UP, Gen2.PROGRAM_WAKE_UP),
    ("Relax", Gen2.PRESET_RELAX, Gen2.PROGRAM_RELAX),
)
BRIGHTNESS: Final = (0x40, 0x80, 0xBF, 0xFF)
MASSAGE_CHANNELS: Final = {"head": 0, "foot": 1}
MASSAGE_MODES: Final = {"regular": Gen2.MODE_ALWAYS_ON, "wave": Gen2.MODE_WAVE}
WAVE_SPEEDS: Final = {"1": 0, "2": 1, "3": 2}
WAVE_DEFAULT_SPEED: Final = "2"
WAVE_START_DELAY: Final = 0.350
MASSAGE_RESET_DELAY: Final = 0.200


def matches_receiver(name: str | None, manufacturer: Mapping[int, bytes] | None) -> bool:
    """Require the exact name predicate and an unambiguous product advertisement.

    LP Comfort searches rendered values for CP/XP, then indexes the first
    value independently. Require the marker and ID together at the start of
    that value and decline conflicting product blocks.
    """
    if name is None or NAME_PART not in name or not manufacturer:
        return False
    values = tuple(manufacturer.values())
    prefixes = (b"CP", b"XP")
    first = values[0]
    product = PRODUCT_ID.to_bytes(2, "little")
    return (
        first[:2] in prefixes
        and first[2:4] == product
        and all(data[:2] not in prefixes or data[2:4] == product for data in values[1:])
    )
