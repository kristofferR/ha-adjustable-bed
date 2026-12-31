"""One MED direct Bluetooth control screen across all hardware versions."""

from dataclasses import dataclass
from typing import Final

from ..codec import smart_mattress_pro as codec


@dataclass(frozen=True, slots=True)
class Preset:
    key: str
    name: str
    code: str
    value: int | None = None

    def frame(self) -> bytes:
        return codec.text(self.code, self.value)


@dataclass(frozen=True, slots=True)
class Setting:
    key: str
    code: str
    options: tuple[str, ...]

    def frame(self, choice: str) -> bytes:
        return codec.text(self.code, self.options.index(choice))


PRESETS: Final = (
    Preset("flat", "Restore flatness", "F1"),
    Preset("equalize", "Equalize pressure", "F2"),
    Preset("support", "Full body support", "F3"),
    Preset("wave", "Full body wave", "F4"),
    Preset("left", "Turn left", "F5"),
    Preset("right", "Turn right", "F6"),
    Preset("auto", "Start automatic mode", "M3", 1),
    Preset("relief", "Start pressure relief", "M4", 1),
)
HOLD: Final = ("0", "10", "30", "45", "60", "90", "120")
SETTINGS: Final = (
    Setting("range", "C4", ("normal", "small")),
    Setting("wave_hold", "C5", HOLD),
    Setting("turn_hold", "C6", HOLD),
)
TURN: Final = Setting("turning", "C7", ("off", "on"))
STRENGTHS: Final = ("low", "medium", "high")
POSES: Final = {
    "0": "Unknown",
    "1": "On back",
    "2": "Left side",
    "3": "Right side",
    "5": "Sitting",
    "9": "Empty",
}
REGIONS: Final = {
    "head": "head",
    "neck": "neck",
    "shoulder": "shoulder",
    "back": "back",
    "wrist": "waist",
    "hip": "hip",
    "leg": "thigh",
    "shank": "lower_leg",
}
