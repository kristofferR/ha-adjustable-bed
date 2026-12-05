"""BLE Adapter and UMEC BLE Adapter classes over the AVEK wire format."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec.avek import control
from ..const import (
    BED_TYPE_MOTECK_TBA3,
    BED_TYPE_UMEC_TBA3,
    CONF_PRODUCT_TYPE,
    CONF_REVERSE_MOTORS,
)
from ..execution import STREAM_HOLD, ExecutionCapabilities

SCAN_PREFIXES: Final = ("TBA3", "TBA4")
MOTOR_FIELDS: Final = {
    "head": "moteck_head_motor",
    "back": "moteck_back_motor",
    "legs": "moteck_foot_motor",
}
MOTOR_CHOICES: Final = {1: "Motor 1", 2: "Motor 2", 3: "Motor 3"}
LOW_WORDS: Final = ((0x0001, 0x0002), (0x0004, 0x0008), (0x0010, 0x0020))
HIGH_WORDS: Final = ((0x2000, 0x1000), (0x0800, 0x0400), (0x8000, 0x4000))
MEMORY_WORDS: Final = {"memory_1": 0x0002, "memory_2": 0x0001, "store": 0x0004}


@dataclass(frozen=True, slots=True)
class Layout:
    label: str
    axes: tuple[str, ...]
    high_words: bool = False
    memory: bool = False

    def default_motor(self, axis: str) -> int:
        return self.axes.index(axis) + 1 if axis in self.axes else 1

    @property
    def controls(self) -> tuple[str, ...]:
        return (
            *(f"{axis}_{direction}" for axis in (*self.axes, "all") for direction in ("up", "down")),
            *(MEMORY_WORDS if self.memory else ()),
        )

    def word(self, action: str, settings: Mapping[str, object]) -> int:
        if action not in self.controls:
            raise ValueError("Control does not belong to this layout")
        if action in MEMORY_WORDS:
            return MEMORY_WORDS[action]
        axis, _, direction = action.rpartition("_")
        down = direction == "down"
        if axis == "all" and self.high_words:
            return 0x0008 if down else 0x0010
        pairs = HIGH_WORDS if self.high_words else LOW_WORDS
        word = 0
        for selected in self.axes if axis == "all" else (axis,):
            motor = settings.get(MOTOR_FIELDS[selected])
            if type(motor) is not int or motor not in MOTOR_CHOICES:
                motor = self.default_motor(selected)
            reverse = settings.get(CONF_REVERSE_MOTORS[motor - 1]) is True
            word |= pairs[motor - 1][down ^ reverse]
        return word

    def frame(self, action: str, settings: Mapping[str, object]) -> bytes:
        return control(self.word(action, settings))


LAYOUTS: Final = {
    "2": Layout("2 motors", ("back", "legs")),
    "3": Layout("3 motors", ("head", "back", "legs")),
    "4": Layout("2 motors (with memory)", ("back", "legs"), high_words=True, memory=True),
    "5": Layout("3 motors (memory motor wiring)", ("head", "back", "legs"), high_words=True),
}
DEFAULT_LAYOUT: Final = "3"
LAYOUT_CHOICES: Final = {key: layout.label for key, layout in LAYOUTS.items()}


def layout_id(settings: Mapping[str, object]) -> str:
    key = settings.get(CONF_PRODUCT_TYPE)
    return key if isinstance(key, str) and key in LAYOUTS else DEFAULT_LAYOUT


def layout_for(settings: Mapping[str, object]) -> Layout:
    return LAYOUTS[layout_id(settings)]


@dataclass(frozen=True, slots=True)
class AdapterProfile:
    label: str
    low_word_refresh_ms: int
    high_word_refresh_ms: int
    execution: ExecutionCapabilities = STREAM_HOLD

    def refresh_ms(self, layout: Layout) -> int:
        return self.high_word_refresh_ms if layout.high_words else self.low_word_refresh_ms


PROFILES: Final = {
    BED_TYPE_MOTECK_TBA3: AdapterProfile("BLE Adapter (MOTECK)", 80, 80),
    BED_TYPE_UMEC_TBA3: AdapterProfile("UMEC BLE Adapter", 120, 80),
}
