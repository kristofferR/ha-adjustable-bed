"""AMINACH Platinum 1.36 and Basic 1.02 controls and layouts."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from ..codec import aminach as codec
from ..codec import avek
from ..const import BED_TYPE_AMINACH, BED_TYPE_AMINACH_BASIC
from ..execution import STREAM_HOLD, ExecutionCapabilities

SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY: Final = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
LAYOUTS: Final = {1: ("back",), 2: ("back", "legs"), 3: ("back", "legs", "head")}
LAYOUT_CHOICES: Final = {1: "Back", 2: "Back and foot", 3: "Back, foot and head"}
KEYS: Final = {
    "sleep": 0xBA,
    "light": 0xD1,
    "memo": 0xE9,
    "back_up": 0x74,
    "back_down": 0x5D,
    "legs_up": 0x46,
    "legs_down": 0x2F,
    "head_up": 0xA3,
    "head_down": 0x8C,
    "release": 0xFF,
}
BASIC_MASKS: Final = {
    "back_up": 0x01,
    "back_down": 0x02,
    "legs_up": 0x04,
    "legs_down": 0x08,
    "head_up": 0x10,
    "head_down": 0x20,
}


@dataclass(frozen=True, slots=True)
class AminachProfile:
    key: str
    name_prefix: str
    controls: Mapping[str, int]
    encode_control: Callable[[int], bytes]
    recognize_on_dispatch: bool = False
    execution: ExecutionCapabilities = STREAM_HOLD
    refresh_ms: int = 170
    memo_refresh_ms: int | None = None
    memo_minimum_ms: int = 0
    default_motor_count: int = 3

    def frame(self, action: str) -> bytes:
        return self.encode_control(self.controls[action])

    def interval(self, action: str) -> int:
        if action == "memo" and self.memo_refresh_ms is not None:
            return self.memo_refresh_ms
        return self.refresh_ms


PLATINUM: Final = AminachProfile(
    "platinum", "AMB2", KEYS, codec.control,
    memo_refresh_ms=90, memo_minimum_ms=160,
)
BASIC: Final = AminachProfile(
    "basic", "AMB3", BASIC_MASKS, avek.control, recognize_on_dispatch=True,
)
PROFILES: Final = {BED_TYPE_AMINACH: PLATINUM, BED_TYPE_AMINACH_BASIC: BASIC}
