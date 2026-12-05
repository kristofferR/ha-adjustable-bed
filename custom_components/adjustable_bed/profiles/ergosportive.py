"""Explicit ErgoSportive 2.5.5 remote subset, without inferred model gates."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum
from typing import Final, Literal

from ..const import CONF_PRODUCT_TYPE, CONF_PROTOCOL_VARIANT
from ..execution import STREAM_HOLD, ExecutionCapabilities

CONF_CONTROLS: Final = "ergosportive_controls"
REFRESH_MS: Final = 100
RELEASE_MS: Final = 500
SECONDARY_MS: Final = 800
BRIGHTNESS_RELEASE_MS: Final = 200
CLOCK_RELEASE_MS: Final = 200
BRIGHTNESS_MAX: Final = 13
MEMORY_DECISION_MS: Final = 200
MEMORY_FIRST_MS: Final = 300
MEMORY_REFRESH_MS: Final = 300
MEMORY_CONTROLS: Final = ("position_1", "position_2")
VARIANTS: Final = {
    "remote": "Remote subset: standard release (not Hardware221)",
    "hardware221": "Remote subset: confirmed Hardware221 release",
}


class AlarmEdition(IntEnum):
    LEGACY = 0
    LIGHT = 1
    FADE = 2


def alarm_edition(bt: str, mcu: str) -> AlarmEdition:
    bluetooth, controller = float(bt), float(mcu)
    if bluetooth >= 2.18 and controller >= 2.05:
        return AlarmEdition.FADE
    if bluetooth >= 2.17 and controller > 2.00:
        return AlarmEdition.LIGHT
    return AlarmEdition.LEGACY


ALARM_POSITIONS: Final = {
    AlarmEdition.LEGACY: ("zero_g", "massage"),
    AlarmEdition.LIGHT: ("zero_g", "massage", "backrest"),
    AlarmEdition.FADE: ("zero_g", "massage", "backrest", "none"),
}
ALARM_LIGHT_EFFECTS: Final = {
    AlarmEdition.LEGACY: (),
    AlarmEdition.LIGHT: ("turn_on", "turn_off"),
    AlarmEdition.FADE: ("fade_on", "fade_off"),
}
FLAT_DELAYS: Final = (0, 20, 40, 60, 80, 100, 120, 240)
ALARM_FADE_DEFAULT: Final = 15
type SensorSide = Literal["left", "right"] | None


@dataclass(frozen=True, slots=True)
class SensorLayout:
    label: str
    channels: tuple[tuple[SensorSide, int | None], ...]
    new_dsp: bool = False


SENSOR_LAYOUTS: Final = {
    "remote_only": SensorLayout("Remote only", ()),
    "old_dsp_normal": SensorLayout("OldDSP, one sleeper", ((None, None),)),
    "old_dsp_left": SensorLayout("OldDSP, left sleeper", (("left", 0),)),
    "old_dsp_right": SensorLayout("OldDSP, right sleeper", (("right", 1),)),
    "old_dsp_double": SensorLayout("OldDSP, two sleepers", (("left", 1), ("right", 0))),
    "new_dsp_single": SensorLayout("NewDSP, one sleeper", ((None, None),), new_dsp=True),
    "new_dsp_double": SensorLayout(
        "NewDSP, two sleepers", (("left", 0), ("right", 1)), new_dsp=True,
    ),
}
SENSORS: Final = {key: layout.label for key, layout in SENSOR_LAYOUTS.items()}
WORDS: Final = {
    "head_up": 1,
    "head_down": 2,
    "feet_up": 4,
    "feet_down": 8,
    "tilt_up": 16,
    "tilt_down": 32,
    "massage_all": 256,
    "massage_timer": 512,
    "massage_feet_up": 1024,
    "massage_head_up": 2048,
    "zero_g": 4096,
    "position_1": 8192,
    "position_2": 16384,
    "lamp": 131072,
    "massage_head_down": 8388608,
    "massage_feet_down": 16777216,
    "flat": 134217728,
}
ACTIONS: Final = {
    "massage_all": "Cycle all-zone massage",
    "massage_timer": "Cycle massage timer",
    "massage_feet_up": "Foot massage up",
    "massage_head_up": "Head massage up",
    "massage_head_down": "Head massage down",
    "massage_feet_down": "Foot massage down",
    "position_1": "Position 1 / lounge",
    "position_2": "Position 2 / TV",
    "lamp": "Toggle bedside lamp",
}
CONTROLS: Final = {
    "head": "Head movement",
    "feet": "Foot movement",
    "tilt": "Tilt movement",
    "flat": "Flat",
    "zero_g": "Zero gravity",
    **ACTIONS,
    "brightness": "Bedside lamp brightness",
}
DEFAULT_CONTROLS: Final = ("head", "feet", "flat", "zero_g")


@dataclass(frozen=True, slots=True)
class Profile:
    key: str
    controls: frozenset[str]
    sensor: str
    execution: ExecutionCapabilities = STREAM_HOLD

    @property
    def sensor_layout(self) -> SensorLayout:
        return SENSOR_LAYOUTS[self.sensor]

    @property
    def secondary_release(self) -> bool:
        return self.key == "hardware221"


def selected(data: Mapping[str, object]) -> Profile:
    variant = data.get(CONF_PROTOCOL_VARIANT)
    sensor = data.get(CONF_PRODUCT_TYPE)
    controls = data.get(CONF_CONTROLS, DEFAULT_CONTROLS)
    if not isinstance(variant, str) or variant not in VARIANTS:
        raise ValueError(CONF_PROTOCOL_VARIANT)
    if not isinstance(sensor, str) or sensor not in SENSORS:
        raise ValueError(CONF_PRODUCT_TYPE)
    if not isinstance(controls, (list, tuple)) or any(
        not isinstance(c, str) or c not in CONTROLS for c in controls
    ):
        raise ValueError(CONF_CONTROLS)
    return Profile(variant, frozenset(controls), sensor)
