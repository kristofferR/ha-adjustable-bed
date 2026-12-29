"""Flexsteel Pulse receiver routes and physical controls."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from ..codec.okin_seating import Group

NUS: Final = tuple(f"6e40000{role}-b5a3-f393-e0a9-e50e24dcca9e" for role in (1, 2, 3))
DOT_SONIC: Final = tuple(f"0000ff{role}-0000-1000-8000-00805f9b34fb" for role in (77, 88, 99))
TICK_MS: Final = 50
SAVE_TICKS: Final = 57
AXES: Final = ("recline", "headrest", "lumbar")


class Wire(StrEnum):
    SEATING = "seating"
    LEGACY = "legacy"
    SONIC = "sonic"
    CB37 = "cb37"
    ELEVATE = "elevate"


@dataclass(frozen=True, slots=True)
class Model:
    key: str
    label: str
    prefix: str
    wire: Wire = Wire.SEATING
    motors: int = 3
    lock: bool = True
    home: bool = True
    slots: int = 4
    accessories: tuple[Group, ...] = ()
    conditional: bool = True

    @property
    def sided(self) -> bool:
        return self.wire == Wire.SEATING

    @property
    def gatt(self) -> tuple[str, str, str]:
        service, write, notify = DOT_SONIC if self.wire == Wire.SONIC else NUS
        return service, write, notify


_FLEX: Final = (Group.HEAT, Group.AIR, Group.SONIC)
MODELS: Final = {
    model.key: model
    for model in (
        Model("audio", "Flexsteel Sonic", "FLX_AUDIO", accessories=_FLEX, conditional=False),
        Model(
            "rush",
            "Flexsteel Rush",
            "FLX_RUSH",
            accessories=(*_FLEX, Group.COOL),
            conditional=False,
        ),
        Model("sofa_okin", "Okin sofa", "SOFA-OKIN", accessories=_FLEX),
        Model("ashley_s", "Ashley AS_BLE_S", "AS_BLE_S"),
        Model("ashley", "Ashley AS_BLE", "AS_BLE"),
        Model(
            "dot_sonic",
            "Okin SF06 sonic module",
            "OKIN-SF06-CTRL",
            Wire.SONIC,
            0,
            False,
            False,
            0,
            (Group.SONIC,),
        ),
        Model("dot_air", "Okin air massage", "OKIN", accessories=_FLEX),
        Model("yoga_5", "Okin Yoga 5", "YOGA_5"),
        Model("yoga", "Okin Yoga", "YOGA"),
        Model("kuka", "Kuka", "KUKA", accessories=_FLEX),
        Model("dot_00", "Okin DOT BLE 00", "DOT_BLE_00", Wire.LEGACY, lock=False, slots=0),
        Model("dot_01", "Okin DOT BLE 01", "DOT_BLE_01", Wire.LEGACY, slots=2),
        Model("dot_02", "Okin DOT BLE 02", "DOT_BLE_02", Wire.LEGACY, slots=2),
        Model("dot_03", "Okin DOT BLE 03", "DOT_BLE_03", Wire.LEGACY, slots=2),
        Model(
            "palliser",
            "Palliser",
            "PALLISER",
            Wire.LEGACY,
            home=False,
            slots=4,
            accessories=(Group.AIR,),
        ),
        Model("cb37", "Okin CB37 common", "SMARTBED", Wire.CB37, 0, False, False, 0),
        Model("elevate", "Star Elevate", "ELEVATE", Wire.ELEVATE, 0, False, False, 0),
    )
}

MODEL_LABELS: Final = {key: model.label for key, model in MODELS.items()}

DOT_KEYS: Final = (0x4, 0x8, 0x40000000, 0x80000000, 0x1, 0x2)
PALLISER_KEYS: Final = (0x1, 0x2, 0x4, 0x8, 0x10, 0x20)
LEGACY_MEMORY: Final = (0x2000, 0x4000)
PALLISER_SAVE: Final = 0x1000
PALLISER_AIR: Final = (0x10000, 0x20000, 0x40000, 0x80000)
KUKA_TONES: Final = ((50, 50, 50), (0, 70, 0), (100, 50, 100))
ASHLEY_MOTOR_PREFIXES: Final = {"ashley": "AS_BLE_P", "ashley_s": "AS_BLE_S"}


def cb37_series(name: str) -> bool:
    suffix = name.casefold().removeprefix("smartbed")
    if suffix.startswith("7"):
        return suffix[1:4] not in ("404", "405")
    return suffix[:2] in ("94", "e4", "a2") or (
        len(suffix) >= 2 and suffix[0] in "bcd" and suffix[1] in "1246"
    )


def identify(name: str, manufacturer: Mapping[int, bytes]) -> Model | None:
    """Match resolved Add Device names, starting with the seating classifier."""
    upper = name.upper()
    if "FLX" not in upper:
        return None
    for model in MODELS.values():
        if not upper.startswith(model.prefix):
            continue
        if model.key == "cb37" and not cb37_series(upper):
            continue
        if model.key == "dot_air" and b"\xa6\xa8" not in manufacturer.get(178, b""):
            continue
        return model
    return None


def ashley_motors(key: str, name: str) -> int | None:
    prefix = ASHLEY_MOTOR_PREFIXES.get(key)
    if prefix is None:
        return None
    match = re.match(prefix + r"([123])(?:$|[^0-9])", name, re.IGNORECASE)
    return int(match[1]) if match else None


def ashley_hardware_motors(hardware: str) -> int | None:
    upper = hardware.upper()
    return next((count for count in (3, 2, 1) if f"CB.03.{count}0" in upper), None)
