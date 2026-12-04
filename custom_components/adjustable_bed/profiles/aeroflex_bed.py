"""Aeroflex Bed 1.0.7 layouts and Bluetooth session parameters."""

from dataclasses import dataclass, field
from typing import Final, NamedTuple

from ..codec.richmat import TransportKey
from ..execution import STREAM_HOLD

NAME: Final = "Aeroflex Bed"
REFRESH_MS: Final = 100
RELEASE_MS: Final = 50
LONG_TICKS: Final = 30
EXECUTION: Final = STREAM_HOLD
ROUTES: Final[tuple[TransportKey, ...]] = ("w1", "w2", "n1")
ROUTE_LABELS: Final = {
    "w1": "WiLinke (FEE9 …34FB)",
    "w2": "WiLinke (FEE9 …34BB)",
    "n1": "Nordic UART (6E400001)",
}


class Code(NamedTuple):
    framed: int
    raw: int | None = None

    def operand(self, *, raw: bool) -> int:
        return self.raw if raw and self.raw is not None else self.framed


class Preset(NamedTuple):
    recall: Code
    save: Code | None = None


@dataclass(frozen=True, slots=True)
class Layout:
    movement: dict[str, Code]
    presets: dict[str, Preset] = field(default_factory=dict)
    memory: tuple[Preset, ...] = ()
    massage: dict[str, Code] = field(default_factory=dict)
    raw_massage: dict[str, Code] | None = None
    light: Code | None = None
    raw_light: bool = True

    def massage_for(self, *, raw: bool) -> dict[str, Code]:
        return self.raw_massage if raw and self.raw_massage is not None else self.massage


LAYOUTS: Final = {
    "6BRM": Layout(
        movement={
            "back_up": Code(0x24, 0x34),
            "back_down": Code(0x25, 0x37),
            "legs_up": Code(0x26, 0x36),
            "legs_down": Code(0x27, 0x41),
            "both_up": Code(0x29, 0x38),
            "both_down": Code(0x2A, 0x39),
        },
    ),
    "A3RM": Layout(
        movement={
            "back_up": Code(0x24, 0x35),
            "back_down": Code(0x25, 0x38),
            "legs_up": Code(0x26, 0x37),
            "legs_down": Code(0x27, 0x41),
            "both_up": Code(0x29, 0x36),
            "both_down": Code(0x2A, 0x39),
        },
        presets={
            "flat": Preset(Code(0x31)),
            "lounge": Preset(Code(0x59, 0x32)),
            "tv": Preset(Code(0x58, 0x33)),
            "zero_gravity": Preset(Code(0x45, 0x34)),
        },
        memory=(Preset(Code(0x2E, 0x42), Code(0x2B)), Preset(Code(0x2F, 0x44), Code(0x2C))),
        massage={
            "massage_mode": Code(0x48),
            "massage_up": Code(0x34),
            "massage_down": Code(0x35),
        },
        raw_massage={
            "massage_start": Code(0x4C),
            "massage_head_up": Code(0x46),
            "massage_feet_up": Code(0x48),
            "massage_feet_down": Code(0x4B),
            "massage_mode": Code(0x4A),
        },
        light=Code(0x3C),
        raw_light=False,
    ),
    "U3RM": Layout(
        movement={
            "back_up": Code(0x24),
            "back_down": Code(0x25),
            "legs_up": Code(0x26),
            "legs_down": Code(0x27),
            # The stock tag-up/down branches after the corresponding preset.
            "lumbar_up": Code(0x3F),
            "lumbar_down": Code(0x40),
            "tilt_up": Code(0x41),
            "tilt_down": Code(0x42),
            "lounge_up": Code(0x71),
            "lounge_down": Code(0x72),
        },
        presets={
            "flat": Preset(Code(0x31)),
            "zero_gravity": Preset(Code(0x45), Code(0x66)),
            "tilt": Preset(Code(0x58), Code(0x64)),
            "lounge": Preset(Code(0x59), Code(0x65)),
            "head_lumbar": Preset(Code(0x6B), Code(0x6A)),
            "anti_snore": Preset(Code(0x46), Code(0x69)),
        },
        memory=(Preset(Code(0x2E), Code(0x2B)),),
        massage={
            "massage_head_up": Code(0x4C),
            "massage_feet_up": Code(0x4E),
            "massage_mode": Code(0x48),
        },
        light=Code(0x3C),
    ),
}
LAYOUT_LABELS: Final = {
    "6BRM": "6BRM (six movement buttons)",
    "A3RM": "A3RM (two memory positions)",
    "U3RM": "U3RM (tilt and lumbar adjustments)",
}
MASSAGE_MINUTES: Final = {10: Code(0x5F), 20: Code(0x63), 30: Code(0x61)}


# Selection uses the trimmed name after the stock scan's untrimmed prefix check.
def layout_matches(layout: str, name: str | None) -> bool:
    return name is not None and name[:4].upper() in {layout, "QRRM"}
