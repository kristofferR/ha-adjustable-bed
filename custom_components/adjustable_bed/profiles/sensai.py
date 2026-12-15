"""TSC SensAI Mattress 1.9. The selected Bluetooth device name determines the pages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, NamedTuple

from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities

SERVICE: Final = "8653000a-43e6-47b7-9cb0-5fc21d4ae340"
WRITE: Final = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
NOTIFY: Final = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
SETTLE_SECONDS: Final = 0.6
VERSION_DELAY: Final = 12
CLOCK_DELAY: Final = 3
PAD_PENDING: Final = 2
SETTING_PENDING: Final = 3


class Limits(NamedTuple):
    minimum: int
    maximum: int
    step: int = 1

    def in_range(self, value: float) -> bool:
        return self.minimum <= value <= self.maximum

    @property
    def values(self) -> range:
        return range(self.minimum, self.maximum + 1, self.step)


MOTOR_LEVEL: Final = Limits(0, 20)
FIRMNESS: Final = Limits(15, 100, 5)
TILE_TEMPERATURE: Final = Limits(30, 42)
TIMER_MINUTES: Final = Limits(0, 480)
VIBRATION_LEVEL: Final = Limits(1, 10)
PAD_TEMPERATURE: Final = Limits(16, 45)

# The eight overlapping sets are independent. In particular M63S does not
# follow M63, and H127B has a motor page but no firmness page.
_SINGLE = frozenset(
    ["D21", "D22", "D23", "D24", "D31", "D32", "D33", "D34", "M31S", "M32S", "M33S", "M34S", "M35S", "M36S", "M37S", "M38S", "M39S", "M61S", "M62S", "M63S", "M64S", "M65S", "M66S", "M67S", "M68S", "M69S"]
)
_AIR = frozenset(
    ["H121", "H122", "H123", "H123B", "H124", "H125", "H126", "H127", "H128", "M31S", "M32S", "M33S", "M34S", "M35S", "M36S", "M37S", "M38S", "M39S", "M61", "M61S", "M62", "M62S", "M63", "M63S", "M64", "M64S", "M65", "M65S", "M66", "M66S", "M67S", "M68S", "M69S"]
)
_MOTORS = frozenset(
    ["D22", "D24", "D26", "D28", "D32", "D34", "D36", "D38", "H123", "H123B", "H125", "H126", "H127", "H127B", "M33S", "M35S", "M36S", "M37S", "M63", "M63S", "M64", "M65S", "M66", "M66S", "M67S"]
)
_HEAT = frozenset(
    ["D23", "D24", "D27", "D28", "D33", "D34", "D37", "D38", "H125", "H126", "M34S", "M35S", "M36S", "M39S", "M64S", "M65", "M65S", "M66", "M66S", "M69S"]
)
_RATES = frozenset(["H126", "H127", "M36S", "M37S", "M38S", "M39S", "M66S", "M67S", "M68S", "M69S"])
_INVERT_ZONES = frozenset(["M61", "M61S", "M62", "M62S", "M63", "M64", "M65", "M66", "M69S"])
_VIBRATION = frozenset(["D21", "D22", "D23", "D24", "D25", "D26", "D27", "D28"])
_KNEADING = frozenset(["D31", "D32", "D33", "D34", "D35", "D36", "D37", "D38"])
MODELS: Final = _AIR | _MOTORS | _HEAT | _KNEADING | _VIBRATION
type Side = Literal["left", "right"]
SIDES: Final[tuple[Side, Side]] = ("left", "right")
ZONES: Final = ("shoulder", "back", "waist", "spine", "hip", "leg")
PRESETS: Final = {
    "15 degrees": 7,
    "Relax legs": 8,
    "Flat": 6,
    "Reading": 9,
    "Zero gravity": 3,
    "Assist wake-up": 10,
    "Cradle": 5,
}
INTENSITY: Final = ("standard", "soft", "experience")
PAD_MODES: Final = ("sleep", "pre_warming", "period_warmth", "spinal_care")
AIR_MODES: Final = ("off", "sleep_aid", "floating")
KNEAD_MODES: Final = ("off", "massage", "traction")
HEAT_ZONES: Final = ((0x10, 0x20), (0x01, 0x02))
LIMIT_AXES: Final = {"head": 1, "left head": 2, "right head": 3, "foot": 4}
LIMIT_ACTIONS: Final = {"Start": 1, "Finish": 2, "Reset": 0xAA}


@dataclass(frozen=True, slots=True)
class Profile:
    model: str
    sides: tuple[Side, ...]
    zones: tuple[str, ...]
    motors: bool
    heat: bool
    rates: bool
    knead: bool
    vibration: bool
    pad: bool
    execution: ExecutionCapabilities = NO_EXECUTION_CAPABILITIES

    @property
    def alarms(self) -> bool:
        return not (self.pad or self.knead)


def identify(name: object) -> Profile | None:
    if not isinstance(name, str) or not name.startswith(("H", "M", "D")):
        return None
    pad = name.partition("_")[0] == "MM"
    token = name.partition("-")[0]
    model = "MM" if pad else token if token in MODELS else "other"
    single = model in _SINGLE
    zones = ZONES if single == (model in _INVERT_ZONES) else ("shoulder", "waist", "hip")
    return Profile(
        model=model,
        sides=SIDES[:1] if single else SIDES,
        # A name with no matching tab leaves the initial firmness page open.
        zones=zones if model in _AIR or model == "other" else (),
        motors=model in _MOTORS,
        heat=model in _HEAT,
        rates=model in _RATES,
        knead=model in _KNEADING or model in _VIBRATION,
        vibration=model in _VIBRATION,
        pad=pad,
    )
