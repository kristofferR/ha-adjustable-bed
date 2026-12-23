"""The BTvibro massage apps: one Brazilian app sold under fifteen names.

Every build carries the same commands. What differs is which controls it shows,
how it finds the characteristic to write to and the names its scan stops at.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ..codec.btvibro import Direction
from ..const import VARIANT_AUTO
from ..execution import ExecutionCapabilities

_OLDER_NAMES: Final = ("HMSoft", "UP 5.0", "BTVibro")
# The last name ends in two spaces.
_NAMES: Final = (*_OLDER_NAMES, "BLE_DRIVE1", "BTVibro  ")


@dataclass(frozen=True, slots=True, kw_only=True)
class App:
    """What one build offers beyond the massage controls they all have."""

    label: str
    package: str
    version: str
    # Names that end its scan. It lists every other named device too.
    names: tuple[str, ...] = _NAMES
    # Writes to FFE1 in FFE0. The others take the first characteristic that
    # can be written without response.
    fixed_writer: bool = False
    quantum: bool = True
    movement: bool = False
    light: bool = False
    sound: bool = False
    heat: bool = False


# fmt: off
APPS: Final[dict[str, App]] = {
    VARIANT_AUTO: App(label="Therapy BTvibro", package="com.therapy.controltherapy", version="1.8.1", movement=True, light=True, sound=True, heat=True),
    "keiko": App(label="Keiko BTvibro", package="com.therapy.controltherapy.keiko", version="1.7.3", light=True, sound=True, heat=True),
    "vida_saude": App(label="Vida&Saúde BTvibro", package="com.therapy.controltherapy.vidaesaude", version="1.7.3", light=True, sound=True, heat=True),
    "kenko": App(label="KenkoLight BTvibro", package="com.therapy.controltherapy.kenko", version="1.7.3", light=True),
    "mills": App(label="mills power", package="com.therapy.controltherapy.mills", version="1.5.5", names=_OLDER_NAMES, fixed_writer=True, light=True),
    "photon": App(label="Photon BTvibro", package="com.therapy.controltherapy.kenkopatto", version="1.4.1", names=_OLDER_NAMES, fixed_writer=True),
    "perfect_spine": App(label="Perfect Spine BTvibro", package="com.therapy.controltherapy.perfectspine", version="1.9.0"),
    "sol": App(label="Sol BTvibro", package="com.therapy.controltherapy.sol", version="1.9.0"),
    "olpe": App(label="Olpe BTvibro", package="com.therapy.controltherapy.olpe", version="1.9.0"),
    "beaumont": App(label="Beaumont BTvibro", package="com.therapy.controltherapy.beaumont", version="1.9.0", quantum=False),
    "eko7": App(label="Eko'7", package="com.therapy.controltherapy.eko7btvibroenterprise", version="1.7.3", movement=True, light=True),
    "relaxtek": App(label="Relaxtek BTvibro", package="com.therapy.controltherapy.relaxtek", version="1.9.0", movement=True, light=True, sound=True, heat=True),
    "maca_desejo": App(label="Maca Desejo BTvibro", package="com.therapy.controltherapy.macadesejo", version="1.9.0", movement=True, light=True, sound=True, heat=True),
    "ciclo_do_sono": App(label="Ciclo do Sono BTvibro", package="com.therapy.controltherapy.ciclodosono", version="1.9.0", movement=True, light=True, sound=True, heat=True),
    "revigore": App(label="Revigore BTvibro", package="com.therapy.controltherapy.revigore", version="1.9.0"),
}
# fmt: on
MATTRESSES: Final = tuple(key for key, app in APPS.items() if not app.movement)
# Cheap Bluetooth modules ship with some of these names, so none proves anything alone.
SCAN_NAMES: Final = frozenset(name for app in APPS.values() for name in app.names)

LEVELS: Final = 10
PROGRAMS: Final = 2000
# The app, not the unit, ends both sessions. A massage starts at the full time.
MASSAGE_MINUTES: Final = tuple(range(5, 61, 5))
HEAT_MINUTES: Final = tuple(range(5, 91, 5))
# Choices in wire order.
HEAT_SIDES: Final = ("both", "right", "left")
QUANTUM: Final = ("off", "2", "4", "8", "10", "12")
LIGHTS: Final = (
    "off",
    "yellow",
    "blue",
    "white",
    "gray",
    "orange",
    "brown",
    "gold",
    "pink",
    "purple",
    "turquoise",
    "green",
    "red",
    "variable_1",
    "variable_2",
    "variable_3",
    "variable_4",
)

# One frame starts a move and the stop frame ends it. Nothing repeats.
EXECUTION: Final = ExecutionCapabilities(hold="latched")
MOVES: Final[dict[str, tuple[str, ...]]] = {
    "back": ("upper",),
    "legs": ("lower",),
    "back_legs": ("upper", "lower"),
}
CONTROLS: Final[dict[str, dict[str, Direction]]] = {
    f"{motor}_{direction}": dict.fromkeys(sections, direction)
    for motor, sections in MOVES.items()
    for direction in ("up", "down")
}
# How long one press of a cover moves it. The app moves for as long as a button is held.
PRESS_MS: Final = 1000
