"""The two explicitly selected direct BLE layouts of Zinus智能 1.0.5."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec import suta, zinus_p2
from ..execution import STREAM_HOLD, ExecutionCapabilities

M666: Final = "m666"
B800: Final = "b800_b900"
MODELS: Final = {
    M666: "M666 app controls",
    B800: "B800 / B900 app controls",
}

M666_SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
B800_SERVICE: Final = "0000ff00-0000-1000-8000-00805f9b34fb"

REFRESH_MS: Final = 150
MAX_REFRESHES: Final = 400
BURST_MS: Final = 100
M666_RELEASE_COUNT: Final = 5
M666_LIGHT_COUNT: Final = 2
M666_TIMER_COUNT: Final = 3
B800_RELEASE_COUNT: Final = 2
B800_INCLINE_RELEASE_COUNT: Final = 3
M666_NOTIFY_DELAY: Final = 1.0
TIMER_CODES: Final = ("00", "20", "33", "50")
LEVEL_CODES: Final = ("00", "10", "20", "30")

P1_COMMANDS: Final = {
    "back_up": "AT+CTRL=BOTH BACK UP",
    "back_down": "AT+CTRL=BOTH BACK DOWN",
    "legs_up": "AT+CTRL=BOTH FOOT UP",
    "legs_down": "AT+CTRL=BOTH FOOT DOWN",
    "combined_up": "AT+CTRL=BOTH TWO UP",
    "combined_down": "AT+CTRL=BOTH TWO DOWN",
    "stop": "AT+CTRL=BOTH STOP",
    "anti_snore": "AT+MODE=BOTH SNORE",
    "tv": "AT+MODE=BOTH TV",
    "zero_g": "AT+MODE=BOTH ZEROG",
    "pilates": "AT+MODE=BOTH PILATES",
    "reading": "AT+MODE=BOTH READ",
    "flat": "AT+MODE=BOTH FLAT",
    "memory_1": "AT+MODE=BOTH M1",
    "save_memory_1": "AT+SETMODE=BOTH M1",
    "light_on": "AT+ENABLE=LIGHT",
    "light_off": "AT+DISABLE=LIGHT",
    "beep": "AT+ENABLE=BEEP",
}


def massage_frame(zone: str, *, timer: bool, code: str) -> bytes:
    field = "DT" if timer else "LV"
    return suta.text(f"AT+MASS=BOTH {zone} {field}{code}")


@dataclass(frozen=True, slots=True)
class Profile:
    service: str
    response: bool
    motors: tuple[str, ...]
    memory_slots: int
    commands: Mapping[str, bytes]
    execution: ExecutionCapabilities
    notify_delay: float = 0.0


PROFILES: Final = {
    M666: Profile(
        M666_SERVICE, False, ("back", "legs", "combined"), 1,
        {key: suta.text(cmd) for key, cmd in P1_COMMANDS.items()},
        STREAM_HOLD, M666_NOTIFY_DELAY,
    ),
    B800: Profile(
        B800_SERVICE, True, ("back", "legs", "head", "feet"), 2,
        zinus_p2.COMMANDS, ExecutionCapabilities(hold="latched"),
    ),
}


def receiver_confirmed(address: object, confirmation: object) -> bool:
    return (
        isinstance(address, str)
        and bool(address)
        and isinstance(confirmation, str)
        and address.casefold() == confirmation.casefold()
    )
