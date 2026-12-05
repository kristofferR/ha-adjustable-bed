"""DEWERT smart remote 2.1 (14), de.dewertokin.dewert."""

from types import MappingProxyType
from typing import Final

from ..codec import okin_nframe as codec
from ..const import BED_TYPE_DEWERT_SMART_REMOTE
from ..execution import ExecutionCapabilities
from .okin_nframe import Hold, OkinNFrameProfile

REFRESH_MS: Final = 90
POLL_SECONDS: Final = 2.0
RANGE_SERVICE: Final = "90311623-25fa-3346-12ef-3cfb7a2556ac"
FEEDBACK_REQUEST: Final = codec.request(4)
LIGHT_KEYS: Final = {"lamp": 0x0C, "under_bed_light": 0x03}

# The exact handsender.csv labels select visible rows, independently of GATT.
LAYOUTS: Final = MappingProxyType({
    "bed 4mot 10 buttons": ("back", "legs", "combined", "bed_height", "chair"),
    "bed 4mot 8 buttons": ("back", "legs", "combined", "bed_height"),
    "bed 2-3mot 4 buttons": ("back", "bed_height"),
    "bed 2mot 6 buttons": ("back", "legs", "combined"),
    "bed 1mot 2 buttons": ("back",),
})
LAYOUT_CHOICES: Final = MappingProxyType({name: name for name in LAYOUTS})
MOTOR_COUNTS: Final = MappingProxyType({
    "bed 4mot 10 buttons": 4,
    "bed 4mot 8 buttons": 4,
    "bed 2-3mot 4 buttons": 2,
    "bed 2mot 6 buttons": 2,
    "bed 1mot 2 buttons": 1,
})

PROFILE: Final = OkinNFrameProfile(
    key=BED_TYPE_DEWERT_SMART_REMOTE,
    name="DEWERT smart remote",
    bed_types=(BED_TYPE_DEWERT_SMART_REMOTE,),
    write="characteristic",
    envelope="revision_selector",
    axes=LAYOUTS["bed 4mot 10 buttons"],
    keys=MappingProxyType({
        "back_up": 0x01, "back_down": 0x02,
        "legs_up": 0x04, "legs_down": 0x08,
        "combined_up": 0x100, "combined_down": 0x200,
        "bed_height_up": 0x10, "bed_height_down": 0x20,
        "chair_up": 0x40, "chair_down": 0x80,
    }),
    hold=Hold(repeat_ms=REFRESH_MS, releases=11, release_ms=REFRESH_MS),
    execution=ExecutionCapabilities(
        hold="stream",
        concurrent=frozenset(f"motor:{axis}" for axis in LAYOUTS["bed 4mot 10 buttons"]),
    ),
)


def confirmed_receiver(address: object, confirmation: object) -> bool:
    """Require the owner to identify the same peer in the app and in HA."""
    return (
        isinstance(address, str)
        and bool(address)
        and isinstance(confirmation, str)
        and address.casefold() == confirmation.strip().casefold()
    )


def decode_feedback(data: bytes, *, plain: bool, mask: int, status: int) -> tuple[int, int]:
    """Reproduce the app's opaque indicator mask and status accumulator."""
    if len(data) < 4:
        return mask, status
    start = 2 if plain else 3
    size = data[0] if plain else (data[0] & 0x0F) - 1
    if size < 0 or (plain and size >= 128) or len(data) < start + size:
        return mask, status
    payload = data[start:start + size]
    opcode = data[start - 1]
    word = int.from_bytes(payload[-8:], "big")
    match opcode:
        case 0x06:
            mask |= word
        case 0x07 | 0x09:
            mask &= ~word
        case 0x08 if size != 6:
            mask ^= word
        case 0x0B:
            half = size // 2
            first = int.from_bytes(payload[:half][-8:], "big")
            second = int.from_bytes(payload[half:2 * half][-8:], "big")
            mask = (first & second & ~0x200) | (mask & 0x200)
            if size % 2:
                status = payload[-1]
    return mask, status


def decode_range(data: bytes) -> int | None:
    """The app displays the signed byte without a verified unit."""
    if len(data) >= 3 and 0 < data[0] < 128 and data[1] == 0x03:
        return int.from_bytes(data[2:3], "big", signed=True)
    return None
