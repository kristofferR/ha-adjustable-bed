"""One- and two-motor layouts from MOTECK TBA5 1.0.2 and its earlier SIGMA BK 1.0.1 release."""

from dataclasses import dataclass
from typing import Final

from ..codec.avek import control
from ..execution import STREAM_HOLD, ExecutionCapabilities

SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
RX: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX: Final = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
SCAN_PREFIXES: Final = ("TBA3", "TBA5SB")
LAYOUT_CHOICES: Final = {1: "One motor", 2: "Back and foot"}
WORDS: Final = {"back_up": 0x01, "back_down": 0x02, "legs_up": 0x04, "legs_down": 0x08}


@dataclass(frozen=True, slots=True)
class Tba5Profile:
    refresh_ms: int = 80
    default_motor_count: int = 2
    execution: ExecutionCapabilities = STREAM_HOLD

    def controls(self, motor_count: int) -> tuple[str, ...]:
        return tuple(WORDS)[: 2 * motor_count] if motor_count in LAYOUT_CHOICES else ()

    def frame(self, action: str) -> bytes:
        return control(WORDS[action])


TBA5: Final = Tba5Profile()
