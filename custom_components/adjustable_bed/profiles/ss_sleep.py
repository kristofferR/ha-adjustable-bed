"""SS-Sleep 1.0.0 (com.sushi.smartbed), over the HHC ``$#`` binary frame of ``codec/motomotion.py``.

Six models. The app reads the model from the Bluetooth name and offers no other choice.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from .hhc_binary import Pair

RELEASE_SENDS: Final = 6

FLAT: Final = 0x0055
POSITIONS: Final = {"anti_snore": 0x0200, "tv": 0x0201, "zero_g": 0x0202}
LIGHT_ON: Final = 0x0222
LIGHT_OFF: Final = 0x0221
# Sent once before a massage key. The app does not say what it does.
MASSAGE_PRELUDE: Final = 0x0220
MASSAGE_BACK: Final = 0x0226
MASSAGE_LEGS: Final = 0x0227
MASSAGE_OFF: Final = 0x0219

_TWO_MOTORS: Final[Mapping[str, Pair]] = {
    "head": (0x0002, 0x0001), "feet": (0x0008, 0x0004), "all_motors": (0x000A, 0x0005),
}


@dataclass(frozen=True, slots=True)
class Model:
    """One bed model. ``motors`` maps each axis to its up and down code."""

    label: str
    motors: Mapping[str, Pair]
    positions: bool = False
    massage: bool = False
    light: bool = False
    # The app draws two preset keys on every model with presets. On SS200-200M
    # and SS200-202 both send the same code, so those have one.
    presets: tuple[int, ...] = ()

    @property
    def motor_count(self) -> int:
        return len(self.motors.keys() - {"all_motors"})


MODELS: Final[dict[str, Model]] = {
    "SS200-200": Model("SS200-200 (head and foot)", _TWO_MOTORS),
    "SS200-200A": Model(
        "SS200-200A (positions, two presets and light)", _TWO_MOTORS,
        positions=True, light=True, presets=(0x0203, 0x0204),
    ),
    "SS200-200M": Model(
        "SS200-200M (massage, one preset and light)", _TWO_MOTORS,
        massage=True, light=True, presets=(0x0203,),
    ),
    "SS200-201M": Model(
        "SS200-201M (positions and massage)", _TWO_MOTORS, positions=True, massage=True,
    ),
    "SS200-202": Model(
        "SS200-202 (positions, massage, one preset and light)", _TWO_MOTORS,
        positions=True, massage=True, light=True, presets=(0x0203,),
    ),
    "SS300-001": Model(
        "SS300-001 (separate left and right backs)",
        {"back": (0x0002, 0x0001), "right_back": (0x0008, 0x0004), "feet": (0x0020, 0x0010)},
    ),
}
BY_NINTH_CHARACTER: Final = dict(zip("012345", MODELS, strict=True))


def accepts(name: str | None) -> bool:
    """Whether the app lists a bed with this Bluetooth name. Case matters."""
    return name is not None and len(name) == 9 and "SS" in name and "CZ" in name


def model_from_name(name: str | None) -> str | None:
    """The model the app opens for a name, or None when it lists or knows no such bed."""
    if name is None or not accepts(name):
        return None
    return BY_NINTH_CHARACTER.get(name[8])
