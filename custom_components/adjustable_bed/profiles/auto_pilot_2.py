"""Auto Pilot 2.0 (Diamond Mattress) 1.3.4. Independent model and PIC gates."""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..codec import auto_pilot_2 as wire
from ..execution import ExecutionCapabilities

PREFIXES = ("WTC-", "BCG", "RZT-", "IoT-")
LAYOUTS = {
    "single": "One person, one side",
    "double": "One person, both sides",
    "shared": "Two people, both sides available",
    "left": "Two people, only left available",
    "right": "Two people, only right available",
}
DURATIONS = (3, 5, 10, 30, 60)
VIBRATION = ("p1", "p2", "p3")
MASSAGE = ("yoga", "relax", "stretch")
LEVELS = {"soft": 1, "medium": 3, "medium_firm": 5, "firm": 10, "extra_firm": 15}
GATT_SECONDS = 5
REPLY_SECONDS = 15
LEGACY_SECONDS = 120
FIRMNESS_SECONDS = 240
FINE_SECONDS = 120
PREPARE_SECONDS = 22
LIVE_SECONDS = 30
EMPTY_SECONDS = 5
POSTURE_SECONDS = 10


@dataclass(frozen=True, slots=True, kw_only=True)
class Model:
    setup: bool = True
    legacy: bool = False
    sensors: bool = False
    bcg: bool = False
    firmness: bool = False
    heater: bool = False
    vibration: bool = False
    massage: bool = False
    chambers: tuple[int, ...] = (2, 2, 1, 1, 1, 1)
    execution: ExecutionCapabilities = ExecutionCapabilities()

    @property
    def angles(self) -> bool:
        return self.sensors and not self.bcg


FOUR = (2, 1, 1, 2)
MODELS = {
    "IoT-MatT": Model(sensors=True, chambers=()),
    "WTC-Matt": Model(sensors=True, chambers=()),
    "WTC-01": Model(legacy=True),
    **{name: Model(legacy=True, bcg=True) for name in ("RZT-TP", "WTC-02", "WTC-03", "WTC-04")},
    "WTC-X0A": Model(sensors=True, heater=True, vibration=True, chambers=()),
    "WTC-X1": Model(setup=False, massage=True, chambers=FOUR),
    "WTC-X2": Model(setup=False, firmness=True, chambers=FOUR),
    "WTC-X3": Model(sensors=True, firmness=True, chambers=FOUR),
    "WTC-X3H": Model(sensors=True, firmness=True, heater=True, chambers=FOUR),
    "WTC-X4A": Model(sensors=True, heater=True, vibration=True, massage=True),
    "WTC-X4B": Model(sensors=True, firmness=True, heater=True, vibration=True, chambers=FOUR),
    "WTC-X5": Model(firmness=True, bcg=True, chambers=FOUR),
    "WTC-X6A": Model(bcg=True, heater=True, vibration=True, massage=True),
    "WTC-X6B": Model(bcg=True, firmness=True, heater=True, vibration=True, chambers=FOUR),
    "WTC-XAB": Model(firmness=True, massage=True, bcg=True, chambers=FOUR),
    "WTC-X3AB": Model(firmness=True, massage=True, sensors=True, chambers=FOUR),
    "WTC-XABV": Model(firmness=True, massage=True, sensors=True, bcg=True, chambers=FOUR),
    "WTC-BCG": Model(bcg=True, chambers=()),
    "BCG": Model(bcg=True, chambers=()),
    "other": Model(setup=False),
}


def identify(name: str) -> str:
    model = name.strip()
    if model == "IoT-Mattress":
        return "IoT-MatT"
    return model if model in MODELS else "other"


@dataclass(frozen=True, slots=True)
class Layout:
    key: str

    @property
    def mode(self) -> int:
        return {"single": 0xCF, "double": 0xBF}.get(self.key, 0xAF)

    @property
    def sides(self) -> tuple[int, ...]:
        if self.key in ("single", "double"):
            return (wire.BOTH,)
        if self.key == "shared":
            return (wire.LEFT, wire.RIGHT, wire.BOTH)
        return (wire.SIDES.index(self.key),)

    def targets(self, side: int) -> tuple[int, ...]:
        if side not in self.sides:
            raise ValueError
        return (wire.LEFT, wire.RIGHT) if self.key == "shared" and side == wire.BOTH else (side,)


@dataclass(frozen=True, slots=True)
class Firmware:
    pic: str = ""
    valve: str = "-"

    def at_least(self, patch: int) -> bool:
        return tuple(int(x or 0) for x in self.pic.split(".")) >= (0, 1, patch)

    def prepare(self, side: int) -> bytes:
        if self.at_least(5):
            return wire.firmness(side, 5, bytes([2]) * 4)
        return wire.firmness(side, 1, bytes(8), 20000)

    def apply(self, side: int, levels: list[int]) -> bytes:
        if len(levels) > 4:
            raise ValueError
        return wire.firmness(side, 7 if self.at_least(14) else 4, bytes(levels).ljust(4, b"\0"))

    def store(self, side: int, selector: int) -> bytes:
        return wire.store(side, 1 if selector == 2 and not self.at_least(14) else selector)


def level(name: str, offsets: dict[str, float] | None) -> list[int]:
    value = LEVELS[name]
    if offsets is not None and LEVELS.keys() <= offsets.keys():
        value = min(40, max(0, math.floor(offsets[name] + 0.5)))
    return [value] * 4
