"""Model selection and control layouts for Axis Adjustable Base 1.0.0 (2)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec import keeson
from ..const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ..execution import STREAM_HOLD

APP_NAME: Final = "Axis Adjustable Base"
NAME_PREFIX: Final = "KSBT0BC"
ALTERNATE_NAME_PREFIX: Final = "Ergo_dock"
REGULAR: Final = keeson.TRANSPORTS["ksbt"]
ALTERNATE: Final = keeson.Transport(
    "6e400020-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400021-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400022-b5a3-f393-e0a9-e50e24dcca9e",
)
POLL_INTERVAL: Final = 1.5
GATT_TIMEOUT: Final = 2.0

PRESETS: Final = {"flat": 0x08000000, "zero_g": 0x1000}
MEMORY: Final = (0x10000, 0x2000, 0x4000)
MASSAGE: Final = {
    "head_massage_up": ("Increase head massage", 0x800),
    "head_massage_down": ("Decrease head massage", 0x800000),
    "foot_massage_up": ("Increase foot massage", 0x400),
    "foot_massage_down": ("Decrease foot massage", 0x1000000),
    "massage_timer": ("Press massage timer key", 0x200),
}
SNORE_WORD: Final = 0x8000
LIGHT_WORD: Final = 0x20000


@dataclass(frozen=True, slots=True)
class Model:
    label: str
    suffix: str
    head: tuple[int, int]
    lumbar: tuple[int, int] | None
    memory_slots: int
    massage_light: bool
    flag: bool
    movement_delay_ms: int
    repeat_ms: int
    poll_count: int
    poll_delay_s: float

    execution = STREAM_HOLD

    @property
    def prefix(self) -> str:
        return NAME_PREFIX + self.suffix

    @property
    def motors(self) -> dict[str, tuple[int, int]]:
        result = {"back": self.head, "legs": (0x04, 0x08)}
        if self.lumbar is not None:
            result["lumbar"] = self.lumbar
        return result


MODELS: Final = {
    "mancini": Model("Mancini", "C", (0x01, 0x02), None, 3, True, True, 10, 30, 1, 0.2),
    "rio_5": Model("Rio 5.0", "D", (0x01, 0x02), (0x10, 0x20), 1, True, False, 100, 200, 3, 0.3),
    "rio_6": Model("Rio 6.0", "B", (0x10, 0x20), None, 3, False, False, 10, 30, 3, 0.2),
}


def model_for_name(name: str) -> str | None:
    """Match the Bluetooth prefix used by the app's three remote choices."""
    return next((key for key, model in MODELS.items() if name.startswith(model.prefix)), None)


def valid_id(name: str) -> bool:
    """Match the stock manual ID after trim, with Java's BMP decimal digits."""
    return (
        len(name) == 16
        and name.startswith(NAME_PREFIX)
        and name[7] in "BCDbcd"
        and all(char.isdecimal() and ord(char) <= 0xFFFF for char in name[8:])
    )


def selected(data: Mapping[str, object]) -> Model:
    """Use the explicit product choice independently of the receiver's ID."""
    key = data.get(CONF_PRODUCT_TYPE)
    if not isinstance(key, str) or key not in MODELS:
        raise ValueError(CONF_PRODUCT_TYPE)
    name = data.get(CONF_BLE_DEVICE_NAME, "")
    if not isinstance(name, str) or (name and not valid_id(name)):
        raise ValueError(CONF_BLE_DEVICE_NAME)
    return MODELS[key]


def transport_for_name(name: str | None) -> keeson.Transport:
    """Only the platform-reported connected name can select the alternate roles."""
    if name and name.startswith(ALTERNATE_NAME_PREFIX):
        return ALTERNATE
    return REGULAR
