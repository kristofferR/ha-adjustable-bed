"""DAUPHIN SMART CONTROL receiver names, layouts and motion commands."""

from dataclasses import dataclass
from typing import Final

from ..codec import okin_nframe, smart_sleep, xiaobao
from ..codec.dauphin import Route
from ..execution import STREAM_HOLD

ROUTES: Final[dict[Route, str]] = {
    "p1": "SmartBed (P1)",
    "p2": "SmartBedd (P2)",
}
MODELS: Final = {
    "fjora": "FJORA",
    "confort": "FJORA CONFORT",
    "signature": "FJORA SIGNATURE",
    "duo": "FJORA DUO",
}
MOTOR_COUNTS: Final = {"fjora": 2, "confort": 3, "signature": 4, "duo": 5}
ACCESSORY_MODELS: Final = frozenset(("confort", "signature"))
WAKE_MODES: Final = {"memory_1": 5, "memory_2": 6, "massage": 8}
REFRESH_MS: Final = 200
STOP_REPEAT_MS: Final = 100
CLOCK_DELAY_MS: Final = 300
MASSAGE_QUERY_DELAY_MS: Final = 200
ALARM_QUERY_DELAY_MS: Final = 300
EXECUTION: Final = STREAM_HOLD
# HA bounds a preset button press because the receiver has no position feedback.
PRESET_PRESS_MS: Final = 5000


def receiver_route(name: str | None) -> Route | None:
    """Recognize the app's ordered, case-insensitive name prefixes."""
    if not isinstance(name, str):
        return None
    lower = name.lower()
    if lower.startswith("smartbedd"):
        return "p2"
    if lower.startswith("smartbed"):
        return "p1"
    return None


@dataclass(frozen=True, slots=True)
class Axis:
    key: str
    label: str
    p1_up: int
    p2_up: int

    def frame(self, route: Route, up: bool) -> bytes:
        direction = 1 if up else 2
        if route == "p1":
            return okin_nframe.frame40(self.p1_up * direction)
        return xiaobao.position(self.p2_up * direction)


_HEAD = Axis("head", "Head", 0x01, 0x01)
_FEET = Axis("feet", "Feet", 0x04, 0x04)
_TILT = Axis("tilt", "Tilt", 0x10, 0x10)
_LUMBAR = Axis("lumbar", "Lumbar", 0x40, 0x40)
LAYOUTS: Final = {
    "fjora": (_HEAD, _FEET),
    "confort": (_HEAD, _FEET, _TILT),
    "signature": (_HEAD, _FEET, _TILT, _LUMBAR),
    "duo": (
        Axis("left_head", "Left head", 0x01, 0x01),
        Axis("right_head", "Right head", 0x04, 0x04),
        Axis("both_heads", "Both heads", 0x05, 0x05),
        Axis("left_tilt", "Left tilt", 0x40, 0x40),
        Axis("right_tilt", "Right tilt", 0x10, 0x10),
        Axis("both_tilts", "Both tilts", 0x50, 0x50),
        Axis("feet", "Feet", 0x40000000, 0x0100),
    ),
}
PRESETS: Final = {
    "preset_flat": (0x08000000, 9),
    "preset_zero_g": (0x00001000, 1),
    "preset_tv": (0x00004000, 3),
    "preset_anti_snore": (0x00008000, 4),
    "preset_memory_1": (0x00010000, 5),
    "preset_memory_2": (0x00040000, 6),
}


def recall(route: Route, preset: str) -> bytes:
    word, slot = PRESETS[preset]
    return okin_nframe.frame40(word) if route == "p1" else xiaobao.recall(slot)


def stop(route: Route) -> bytes:
    return okin_nframe.frame40(0) if route == "p1" else xiaobao.position(0)


def save(preset: str) -> bytes:
    return smart_sleep.preset("p2", preset.removeprefix("preset_"), save=True)
