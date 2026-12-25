"""The two separate receivers controlled by Beyond Sleep 1.0.0."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from ..codec import okin_5a, okin_nframe, vibra_sonic
from ..const import CONF_BEYOND_SLEEP_RECEIVER

BASE_TRANSPORT: Final = okin_5a.TRANSPORTS["nus"]
ACCESSORY_TRANSPORT: Final = okin_5a.Transport(
    vibra_sonic.SERVICE, vibra_sonic.WRITE, vibra_sonic.NOTIFY,
)
BASE_REFRESH_MS: Final = 100
MEMORY_CHORD_MS: Final = 6000
MANUFACTURER_TIMEOUT_S: Final = 2
ACCESSORY_TICK_MS: Final = 250
ACCESSORY_LONG_MS: Final = ACCESSORY_TICK_MS * 6


class BaseDialect(StrEnum):
    """The session-selected format for ordinary base commands."""

    OPCODE = "opcode"
    MASK = "mask"


@dataclass(frozen=True, slots=True)
class BaseKey:
    opcode: int
    mask: int

    def frame(self, dialect: BaseDialect) -> bytes:
        if dialect is BaseDialect.OPCODE:
            return okin_5a.command(self.opcode)
        if self.mask > 0xFFFFFFFF:
            return okin_nframe.frame(self.mask, 8)
        return okin_nframe.frame40(self.mask)


BASE_KEYS: Final = {
    "head_up": BaseKey(0x00, 0x00000001),
    "head_down": BaseKey(0x01, 0x00000002),
    "foot_up": BaseKey(0x02, 0x00000004),
    "foot_down": BaseKey(0x03, 0x00000008),
    "both_up": BaseKey(0x0C, 0x00000005),
    "both_down": BaseKey(0x0D, 0x0000000A),
    "stop": BaseKey(0x0F, 0x00000000),
    "flat": BaseKey(0x10, 0x08000000),
    "zero_g": BaseKey(0x13, 0x00001000),
    "anti_snore": BaseKey(0x16, 0x00008000),
    "memory_1": BaseKey(0x1A, 0x00010000),
    "memory_2": BaseKey(0x1B, 0x00040000),
    "light": BaseKey(0x71, 0x0002000000000000),
    "save_zero_g": BaseKey(0x90, 0x80001000),
    "save_memory_1": BaseKey(0x94, 0x08010000),
    "save_memory_2": BaseKey(0x95, 0x08040000),
    "reset_memory": BaseKey(0x96, 0x88000000),
}
BASE_HOLDS: Final = tuple(
    key for key in BASE_KEYS if key != "stop" and not key.startswith(("save_", "reset_"))
)
POSITIONS: Final = ("flat", "zero_g", "anti_snore", "memory_1", "memory_2")
MOTORS: Final = ("head_up", "head_down", "foot_up", "foot_down", "both_up", "both_down")
ACCESSORY_KEYS: Final = {
    "power": 0x000001,
    "mode": 0x000400,
    "mode_long": 0x000800,
    "vibration_up": 0x000200,
    "vibration_down": 0x000100,
    "vibration_toggle": 0x001000,
}


def receiver_confirmed(data: Mapping[str, object], address: str) -> bool:
    """Require the address the operator explicitly selected in the stock app."""
    confirmed = data.get(CONF_BEYOND_SLEEP_RECEIVER)
    return bool(address) and isinstance(confirmed, str) and confirmed.casefold() == address.casefold()
