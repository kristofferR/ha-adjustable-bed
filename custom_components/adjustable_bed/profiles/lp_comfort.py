"""Receiver selection and controls from LP Comfort 1.16.0's Gen2 catalog."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec.leggett_gen2 import LeggettGen2Commands as Gen2
from ..codec.leggett_gen2 import memory_recall, memory_save
from ..const import LEGGETT_GEN2_READ_CHAR_UUID, LEGGETT_GEN2_WRITE_CHAR_UUID
from ..execution import ExecutionCapabilities

WRITE: Final = LEGGETT_GEN2_WRITE_CHAR_UUID
ACK: Final = "45e25102-3171-4cfc-ae89-1d83cf8d8071"
STATE: Final = LEGGETT_GEN2_READ_CHAR_UUID

PRODUCT_ID: Final = 10000
NAME_PART: Final = "Smart Bed"
EXECUTION: Final = ExecutionCapabilities(hold="stream")
MOTION_INTERVAL_MS: Final = 250
# Home Assistant uses a finite gesture for a tap. Held gestures use the lease.
TAP_REFRESHES: Final = 4
MOVEMENT: Final = {
    "back_up": Gen2.MOTOR_HEAD_UP,
    "back_down": Gen2.MOTOR_HEAD_DOWN,
    "legs_up": Gen2.MOTOR_FEET_UP,
    "legs_down": Gen2.MOTOR_FEET_DOWN,
    "pillow_up": Gen2.MOTOR_PILLOW_UP,
    "pillow_down": Gen2.MOTOR_PILLOW_DOWN,
    "lumbar_up": Gen2.MOTOR_LUMBAR_UP,
    "lumbar_down": Gen2.MOTOR_LUMBAR_DOWN,
}
RELEASE: Final = Gen2.motor_move(stop="0123")
HEARTBEAT: Final = b"HBEAT"
SNORE_SAVE: Final = b"SNPOS 0"
BRIGHTNESS: Final = (0x40, 0x80, 0xBF, 0xFF)
MASSAGE_CHANNELS: Final = {"head": 0, "foot": 1}
MASSAGE_MODES: Final = {
    "regular": Gen2.MODE_ALWAYS_ON,
    "wave": Gen2.MODE_WAVE,
    "pulse": Gen2.MODE_PULSE,
}
WAVE_SPEEDS: Final = {"1": 0, "2": 1, "3": 2}
WAVE_DEFAULT_SPEED: Final = "2"
WAVE_START_DELAY: Final = 0.350
MASSAGE_RESET_DELAY: Final = 0.200
VERSION_INTERVAL: Final = 0.750
ADVANCED_READ_INTERVAL: Final = 0.250
ADVANCED_SAVE_DELAY: Final = 0.750
ADVANCED_ESP_MIN: Final = (1, 3, 0, True)
ADVANCED_STM_MIN: Final = (0, 3, 0, True)


PALETTE: Final = {
    "white": (0xFF, 0xFF, 0xFF),
    "red": (0xFF, 0x00, 0x00),
    "crimson": (0xDB, 0x14, 0x3C),
    "salmon": (0xFF, 0xA0, 0x7A),
    "orange": (0xFF, 0xA6, 0x00),
    "gold": (0xFF, 0xD4, 0x00),
    "yellow": (0xFF, 0xFF, 0x00),
    "green": (0x00, 0xFF, 0x00),
    "cyan": (0x00, 0xFF, 0xFF),
    "sky_blue": (0x87, 0xCE, 0xEA),
    "blue": (0x00, 0x00, 0xFF),
    "lavender": (0x9F, 0x80, 0xFF),
    "purple": (0xA0, 0x21, 0xEF),
    "magenta": (0xFF, 0x00, 0xFF),
    "pink": (0xFF, 0xBF, 0xCC),
}
_COLORS_15: Final = tuple(PALETTE)
_COLORS_10: Final = (
    "white", "red", "crimson", "orange", "gold", "yellow", "green", "blue", "purple", "pink",
)


@dataclass(frozen=True, slots=True)
class Light:
    """Catalog options that enable the app's light controls."""

    colors: tuple[str, ...]
    brightness: bool = True
    advanced: bool = False

    @property
    def saves_default(self) -> bool:
        return self.brightness or len(self.colors) > 1


_FLAT: Final = "Flat"
_SNORE: Final = "Anti-snore"
_STANDARD: Final = (_FLAT, "Unwind", "Sleep", "Wake up", "Relax", _SNORE)
_HEAD_FOOT: Final = ("back", "legs")
_THREE_AXES: Final = ("pillow", "back", "legs")
_FOUR_AXES: Final = ("pillow", "back", "lumbar", "legs")
_WAVE: Final = ("regular", "wave")
_PULSE: Final = ("regular", "pulse")
_WHITE: Final = Light(("white",))
_COLOR: Final = Light(_COLORS_15)
_ADVANCED_COLOR: Final = Light(_COLORS_15, advanced=True)
_SHORT_COLOR: Final = Light(_COLORS_10)


@dataclass(frozen=True, slots=True)
class Catalog:
    """Rendered controls for one populated Gen2 asset."""

    axes: tuple[str, ...] = _HEAD_FOOT
    positions: tuple[str, ...] = _STANDARD
    zones: tuple[str, ...] = ("head", "foot")
    modes: tuple[str, ...] = _WAVE
    light: Light | None = _COLOR
    settings_timers: bool = False

    @property
    def memories(self) -> tuple[tuple[str, bytes, bytes], ...]:
        if not self.positions:
            return ()
        recall_offset = int(self.positions[0] != _FLAT)
        return tuple(
            (name, memory_recall(index + recall_offset), memory_save(index))
            for index, name in enumerate(self.positions)
            if name not in (_FLAT, _SNORE)
        )

    @property
    def has_flat(self) -> bool:
        return _FLAT in self.positions

    @property
    def has_snore(self) -> bool:
        return _SNORE in self.positions


CATALOG: Final = {
    5: Catalog(axes=_FOUR_AXES),
    7: Catalog(axes=_FOUR_AXES, light=_ADVANCED_COLOR),
    8: Catalog(light=_SHORT_COLOR),
    9: Catalog(axes=_THREE_AXES, light=_SHORT_COLOR),
    10000: Catalog(),
    10002: Catalog(axes=_THREE_AXES),
    10010: Catalog(axes=_FOUR_AXES, light=_ADVANCED_COLOR, settings_timers=True),
    10011: Catalog(axes=("back",), positions=(_FLAT, "Unwind"), zones=(), modes=(), light=None),
    10012: Catalog(
        positions=("Sleep", "Wake up", "Relax", _FLAT, _SNORE),
        zones=("head",), modes=_PULSE, light=Light(("white",), brightness=False),
    ),
    10013: Catalog(
        axes=_THREE_AXES, positions=(_FLAT, "Sleep", "Tilt"), zones=(), modes=(), light=None,
    ),
    10014: Catalog(
        axes=(), positions=(), modes=("regular", "wave", "pulse"),
        light=Light(_COLORS_15, brightness=False),
    ),
    10015: Catalog(axes=("pillow", "lumbar"), positions=(_FLAT,), modes=_PULSE, light=_WHITE),
    10016: Catalog(
        axes=("lumbar",), positions=(_FLAT, "Rls", "Sleep"), zones=("head",), modes=(),
        light=Light(("blue",)),
    ),
    10017: Catalog(axes=("back", "lumbar", "legs"), positions=(), zones=("foot",), light=None),
    10018: Catalog(
        axes=_FOUR_AXES, positions=(_FLAT, "Sleep", "Unwind", "Wake up", "Relax", _SNORE),
        zones=(), modes=(), light=None,
    ),
    10019: Catalog(axes=("back",), positions=(_FLAT, "Unwind"), zones=(), modes=(), light=_WHITE),
}
MEMORIES: Final = CATALOG[PRODUCT_ID].memories


def catalog_id(product: int) -> int | None:
    """Resolve a direct or fallback asset without changing the advertised ID."""
    if product in CATALOG:
        return product
    if 12000 <= product <= 13999 and (mapped := product - 12000) in CATALOG:
        return mapped
    if 10000 <= product <= 19999:
        return 5
    return None


def receiver_product(name: str | None, manufacturer: Mapping[int, bytes] | None) -> int | None:
    """Read the product word the app reads, without accepting conflicting blocks.

    The app admits a CP/XP marker anywhere in the hex text of the values,
    joined as a list, and always reads the product from bytes 2-3 of the first.
    A later value that starts with its own different product word could be the
    app's first value, so it makes the product ambiguous.
    """
    if name is None or NAME_PART not in name or not manufacturer:
        return None
    values = tuple(manufacturer.values())
    rendered = ", ".join(data.hex() for data in values)
    prefixes = (b"CP", b"XP")
    first = values[0]
    if len(first) < 4 or not any(prefix.hex() in rendered for prefix in prefixes):
        return None
    word = first[2:4]
    if any(
        data[:2] in prefixes and len(data) >= 4 and data[2:4] != word for data in values[1:]
    ):
        return None
    product = int.from_bytes(word, "little")
    return product if catalog_id(product) is not None else None
