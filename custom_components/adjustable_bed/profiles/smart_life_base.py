"""Smart Life Base 1.0.0 local choices and UART timing."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Final

from ..codec import sleep_assistant as codec
from ..const import CONF_BLE_DEVICE_NAME
from . import sleep_assistant as app
from . import sleep_assistant_series as catalog

SERIES: Final = app.SeriesCatalog(catalog.SMART_LIFE_BASE, catalog.SMART_LIFE_BASE_ANTI_SNORE)
PRESETS: Final = {key: app.MODEL_KEYS[key] for key in ("o1", "o2", "o3", "o4")}
CONTROLS: Final = {key: app.MASSAGE_KEYS[key] for key in ("m1", "m2", "m3", "m4", "m5", "m6")}
CONF_SLEEP_LAYOUT: Final = "smart_life_sleep_layout"
SLEEP_LAYOUTS: Final = {
    "off": "Off",
    "normal": "One sleeper",
    "left": "Left side",
    "right": "Right side",
    "dual": "Both sides separately",
}
DIRECTIONS: Final = ("head_up", "head_down", "feet_up", "feet_down")
REFRESH_MS: Final = 100
MOTOR_RELEASE: Final = (100,)
PRESS_RELEASE: Final = (300, 200, 200)
TOOLBAR_RELEASE: Final = (400, 200, 200, 200)


def valid_identity(name: object) -> bool:
    return isinstance(name, str) and (
        not name or len(name) >= 8 and name[-8:].isascii() and name[-8:].isdecimal()
    )


def selected(data: Mapping[str, object]) -> app.SleepAssistantProfile:
    name = data.get(CONF_BLE_DEVICE_NAME, "")
    if not isinstance(name, str) or not valid_identity(name):
        raise ValueError("Use the selected Bluetooth identifier ending in eight decimal digits")
    profile = app.selected(
        {
            **data,
            app.CONF_SLEEP_ASSISTANT_IDENTITY: name[-8:],
            app.CONF_SLEEP_ASSISTANT_LIGHTING: "none",
        },
        SERIES,
    )
    if not PRESETS.keys() >= set(profile.presets) or not CONTROLS.keys() >= profile.controls:
        raise ValueError("Unknown Smart Life Base preset or massage key")
    presets = tuple(dict.fromkeys(profile.presets))
    controls = profile.controls
    if {"m3", "m4"} <= controls or not {"m5", "m6"} <= controls:
        controls -= {"m5", "m6"}
    return replace(profile, key="smart_life_base", presets=presets, controls=controls)


def key_frame(key: int) -> bytes:
    if key in (app.WORDS["relax"], app.WORDS["tv"]):
        return codec.aa_key(key | 0x08000000)
    return codec.instruction(key)
