"""Typed app profiles and model selection for SUTA (Intretech) 1.0.3 (`com.intretech.app.suta`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ..codec import suta_intretech as wire
from ..execution import ExecutionCapabilities

APP_NAME: Final = "SUTA (Intretech)"
APP_PACKAGE: Final = "com.intretech.app.suta"
APP_VERSION: Final = "1.0.3 (3)"

CONF_SUTA_INTRETECH_PIN: Final = "suta_intretech_pin"
DEFAULT_PIN: Final = "123456"

SCAN_SUBSTRING: Final = "suta"
SCAN_EXCLUDED_PREFIX: Final = "suta voice"
SCAN_MIN_RSSI_EXCLUSIVE: Final = -70

MODEL_200I: Final = "suta_200i"
MODEL_500I: Final = "suta_500i"
MODEL_800L: Final = "suta_800l"
MODEL_800H: Final = "suta_800h"
MODEL_900I: Final = "suta_900i"

MODEL_NAME_PREFIXES: Final[tuple[tuple[str, str], ...]] = (
    ("SUTA 200i", MODEL_200I),
    ("SUTA i200", MODEL_200I),
    ("SUTA 500i", MODEL_500I),
    ("SUTA 800l", MODEL_800L),
    ("SUTA 800h", MODEL_800H),
    ("SUTA 900i", MODEL_900I),
)

MODEL_CHOICES: Final[dict[str, str]] = {
    "auto": "Automatic (from Bluetooth name)",
    MODEL_200I: "SUTA 200i / i200 (2 motors)",
    MODEL_500I: "SUTA 500i (2 motors, massage, 1 memory)",
    MODEL_800L: "SUTA 800l (3 motors with lumbar, massage, light)",
    MODEL_800H: "SUTA 800h (3 motors with head tilt, massage, light)",
    MODEL_900I: "SUTA 900i (4 motors, massage, light)",
}

# Timing constants proven in com.intretech.app.suta 1.0.3
MIN_INTER_FRAME_MS: Final = 120
SAVED_PIN_DELAY_S: Final = 0.5
INIT_BED_COUNT_DELAY_S: Final = 0.10
INIT_POSITION_DELAY_S: Final = 0.12  # +220ms total
INIT_BED_COUNT_RETRY_DELAY_S: Final = 0.12  # +340ms total
INIT_SYNC_TIME_DELAY_S: Final = 0.08  # +420ms total
INIT_VERSION_DELAY_S: Final = 0.12  # +540ms total
ACK_TIMEOUT_S: Final = 2.0
EXECUTION: Final = ExecutionCapabilities(hold="latched")

# Wake actions mapped to SUTA alarm positionId (DeviceClockManage.PositionId)
ALARM_ACTION_TO_POS_ID: Final[dict[str, int]] = {
    "zero_g": wire.ALARM_POS_ZEROG,
    "flat": wire.ALARM_POS_FLAT,
    "memory_1": wire.ALARM_POS_M1,
    "memory_2": wire.ALARM_POS_M2,
    "all_up": wire.ALARM_POS_BACK_FOOT,
}
ALARM_500I_ACTION_TO_POS_ID: Final[dict[str, int]] = {
    "zero_g": wire.ALARM_POS_ZEROG,
    "flat": wire.ALARM_POS_FLAT,
    "memory_1": wire.ALARM_POS_MEMORY,
    "all_up": wire.ALARM_POS_BACK_FOOT,
}


@dataclass(frozen=True, slots=True)
class ModelLayout:
    """Hardware controls exposed by one SUTA (Intretech) model layout."""

    key: str
    label: str
    motors: tuple[str, ...]  # subset of ("head", "back", "lumbar", "legs")
    memory_slots: int  # 0 (200i), 1 (500i), 2 (800/900)
    uses_500i_memory: bool
    has_massage: bool
    uses_500i_massage: bool
    has_light: bool
    supports_light_sensor_gate: bool
    alarm_wake_actions: tuple[str, ...]
    diagnostic_has_head: bool
    diagnostic_has_lumbar: bool


LAYOUTS: Final[dict[str, ModelLayout]] = {
    MODEL_200I: ModelLayout(
        key=MODEL_200I,
        label="SUTA 200i / i200",
        motors=("back", "legs"),
        memory_slots=0,
        uses_500i_memory=False,
        has_massage=False,
        uses_500i_massage=False,
        has_light=False,
        supports_light_sensor_gate=False,
        alarm_wake_actions=("zero_g", "flat", "all_up"),
        diagnostic_has_head=False,
        diagnostic_has_lumbar=False,
    ),
    MODEL_500I: ModelLayout(
        key=MODEL_500I,
        label="SUTA 500i",
        motors=("back", "legs"),
        memory_slots=1,
        uses_500i_memory=True,
        has_massage=True,
        uses_500i_massage=True,
        has_light=False,
        supports_light_sensor_gate=False,
        alarm_wake_actions=("zero_g", "flat", "memory_1", "all_up"),
        diagnostic_has_head=False,
        diagnostic_has_lumbar=False,
    ),
    MODEL_800L: ModelLayout(
        key=MODEL_800L,
        label="SUTA 800l",
        motors=("back", "lumbar", "legs"),
        memory_slots=2,
        uses_500i_memory=False,
        has_massage=True,
        uses_500i_massage=False,
        has_light=True,
        supports_light_sensor_gate=True,
        alarm_wake_actions=("zero_g", "flat", "memory_1", "memory_2", "all_up"),
        diagnostic_has_head=False,
        diagnostic_has_lumbar=True,
    ),
    MODEL_800H: ModelLayout(
        key=MODEL_800H,
        label="SUTA 800h",
        motors=("head", "back", "legs"),
        memory_slots=2,
        uses_500i_memory=False,
        has_massage=True,
        uses_500i_massage=False,
        has_light=True,
        supports_light_sensor_gate=True,
        alarm_wake_actions=("zero_g", "flat", "memory_1", "memory_2", "all_up"),
        diagnostic_has_head=True,
        diagnostic_has_lumbar=False,
    ),
    MODEL_900I: ModelLayout(
        key=MODEL_900I,
        label="SUTA 900i",
        motors=("head", "back", "lumbar", "legs"),
        memory_slots=2,
        uses_500i_memory=False,
        has_massage=True,
        uses_500i_massage=False,
        has_light=True,
        supports_light_sensor_gate=True,
        alarm_wake_actions=("zero_g", "flat", "memory_1", "memory_2", "all_up"),
        diagnostic_has_head=True,
        diagnostic_has_lumbar=True,
    ),
}


def is_intretech_mac(address: str | None) -> bool:
    """Return True when ``address`` selects the framed Intretech protocol (``A4:0D:BC``)."""
    return isinstance(address, str) and address.upper().startswith(wire.INTRETECH_MAC_PREFIX)


def matches_scan_name(name: str | None) -> bool:
    """Return True when an advertised BLE name passes the app's scan filter."""
    if not isinstance(name, str) or not name:
        return False
    lowered = name.lower()
    return SCAN_SUBSTRING in lowered and not lowered.startswith(SCAN_EXCLUDED_PREFIX)


def has_exact_model_prefix(name: str | None) -> bool:
    """Return True when ``name`` starts with one of the app's six case-sensitive model prefixes."""
    if not isinstance(name, str):
        return False
    return any(name.startswith(prefix) for prefix, _ in MODEL_NAME_PREFIXES)


def model_key_for_name(name: str | None, *, intretech: bool = True) -> str:
    """Resolve the model layout key from a BLE name, matching ``Remote(Old)Fragment``."""
    if isinstance(name, str):
        if name.startswith(("SUTA 200i", "SUTA i200")):
            return MODEL_200I
        if name.startswith("SUTA 500i"):
            return MODEL_500I
        if intretech:
            if name.startswith("SUTA 800l"):
                return MODEL_800L
            if name.startswith("SUTA 800h"):
                return MODEL_800H
    return MODEL_900I


def resolve_layout(variant: str | None, name: str | None, *, intretech: bool) -> ModelLayout:
    """Resolve the active :class:`ModelLayout` from an explicit variant or BLE name."""
    if isinstance(variant, str) and variant in LAYOUTS:
        # RemoteOldFragment only has 200i, 500i and 900i layouts (800l/800h fall through to 900i).
        if not intretech and variant in (MODEL_800L, MODEL_800H):
            return LAYOUTS[MODEL_900I]
        return LAYOUTS[variant]
    return LAYOUTS[model_key_for_name(name, intretech=intretech)]


def is_valid_pin(pin: object) -> bool:
    """Validate a 6-digit numeric PIN (empty uses the factory default ``123456``)."""
    if pin in (None, ""):
        return True
    return isinstance(pin, str) and len(pin) == 6 and pin.isascii() and pin.isdecimal()


def effective_pin(pin: object) -> str:
    """Return the configured 6-digit PIN or the app's factory default ``123456``."""
    if isinstance(pin, str) and len(pin) == 6 and pin.isascii() and pin.isdecimal():
        return pin
    return DEFAULT_PIN
