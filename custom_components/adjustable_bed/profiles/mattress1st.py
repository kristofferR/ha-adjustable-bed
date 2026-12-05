"""The direct BLE route of Mattress1st Remote 1.3 (3)."""

from collections.abc import Mapping
from math import exp
from typing import Final

from ..codec.personal_comfort import V1_SERVICE, V1_WRITE, xor
from ..const import CONF_MATTRESS1ST_CONFIRMED_ADDRESS
from ..execution import ExecutionCapabilities
from ..validators import is_valid_mac_address

SERVICE_UUID: Final = V1_SERVICE
CONTROL_UUID: Final = V1_WRITE
RECEIVER_NAME: Final = "Reverie"

DIRECTIONS: Final = {"back_up": 0x01, "legs_up": 0x02, "back_down": 0x03, "legs_down": 0x04}
PRESETS: Final = {"flat": 0x05, "zero_g": 0x15, "anti_snore": 0x16}
LIFT_RELEASE: Final = 0xFF
MASSAGE_STEPS: Final = {
    "massage_head_up": 0x31,
    "massage_foot_up": 0x32,
    "massage_head_down": 0x33,
    "massage_foot_down": 0x34,
}
MASSAGE_RELEASE: Final = 0x00
MASSAGE_STOP: Final = 0x35
WAVES: Final = (0x41, 0x42)
LIFT_TARGETS: Final = {"head": 0x51, "foot": 0x52}
LIFT_TARGET_MAX: Final = 100
MASSAGE_LEVELS: Final = {"head": 0x53, "foot": 0x54}
MASSAGE_LEVEL_MIN: Final = 1
MASSAGE_LEVEL_MAX: Final = 10
LIGHT_LEVEL_MAX: Final = 10
# Later whole-minute values saturate to the same wire word.
LIGHT_TIMEOUT_MAX_MINUTES: Final = (0xFFFF + 59) // 60
LIGHT_TIMER_OPTIONS: Final = ("Off", *(f"{n} min" for n in range(1, LIGHT_TIMEOUT_MAX_MINUTES + 1)))
MEMORY_SLOTS: Final = 4
NIGHTLIGHT_TOGGLE: Final = xor(None)

# The app issues one direction frame and a release. These are HA duration bounds.
TAP_MS: Final = 100
EXECUTION: Final = ExecutionCapabilities(hold="latched", hold_controls=frozenset(DIRECTIONS))


def confirmed_address(data: Mapping[str, object], address: object) -> bool:
    """Match the owner-entered address to the selected receiver."""
    answer = data.get(CONF_MATTRESS1ST_CONFIRMED_ADDRESS)
    return (
        isinstance(address, str)
        and is_valid_mac_address(address)
        and isinstance(answer, str)
        and answer.strip().upper() == address.upper()
    )


def memory(slot: int, *, save: bool = False) -> bytes:
    """Build the intended slot's frame."""
    if type(slot) is not int or not 1 <= slot <= MEMORY_SLOTS:
        raise ValueError("Mattress1st memory slot must be 1 through 4")
    return xor((0x20 if save else 0x10) + slot)


def value_frame(opcode: int, value: int) -> bytes:
    """Insert the app's single-byte value before the XOR."""
    return xor(opcode, bytes((value & 0xFF,)))


def _light_word(opcode: int, word: int) -> bytes:
    return bytes((0x55, opcode)) + word.to_bytes(2, "big")


def nightlight_brightness(progress: int) -> bytes:
    """Encode the app's 0–10 progress, including its nonzero minimum."""
    return _light_word(0x5A, int(exp(10.373459 * (0.47 * (progress / 10.0) + 0.53))))


def nightlight_timeout(seconds: int) -> bytes:
    """Encode the app's timeout word. Zero disables the timeout."""
    return _light_word(0x5F, min(seconds, 0xFFFF))


def full_massage() -> tuple[bytes, bytes]:
    return (
        value_frame(MASSAGE_LEVELS["foot"], MASSAGE_LEVEL_MAX),
        value_frame(MASSAGE_LEVELS["head"], MASSAGE_LEVEL_MAX),
    )


def wave(opcode: int) -> tuple[bytes, bytes]:
    return (xor(MASSAGE_STOP), xor(opcode))
