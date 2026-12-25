"""Stagehands app profile (``com.rovothome.stagehandss`` 1.0.0 / 12).

Defines the two furniture models shipped by the Stagehands app:

- **Ceily:** ceiling-mounted motorized lift with inverted app position polarity,
  position-coupled Main Light (Direct/Ceiling), Mood light, and Head light.
- **Wally:** wall-mounted motorized unit with direct position polarity,
  Main Light (Direct), and Mood light.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ..codec.stagehands import (
    AUTH_USER_SERVICE,
    DEVICE_STATUS_SERVICE,
    EVENT_LOG_SERVICE,
    LED_SERVICE,
    MOTOR_V1_SERVICE,
    UNIFIED_V2_SERVICE,
    ErrorCode,
    LightChannel,
)

APP_NAME: Final = "Stagehands"

MODEL_CEILY: Final = "ceily"
MODEL_WALLY: Final = "wally"

MODEL_CHOICES: Final[dict[str, str]] = {
    MODEL_CEILY: "Ceily",
    MODEL_WALLY: "Wally",
}

NAME_TOKENS: Final[tuple[str, ...]] = (MODEL_CEILY, MODEL_WALLY)

# App service discovery requires at least one Stagehands application service.
APP_SERVICES: Final[frozenset[str]] = frozenset(
    {
        MOTOR_V1_SERVICE,
        EVENT_LOG_SERVICE,
        LED_SERVICE,
        AUTH_USER_SERVICE,
        UNIFIED_V2_SERVICE,
        DEVICE_STATUS_SERVICE,
    }
)

# Queue/I/O timeouts from d5/r.java (3000 ms control, 4000 ms status/FW, 5000 ms auth/user).
CONTROL_WRITE_TIMEOUT_S: Final = 3.0
STATUS_READ_TIMEOUT_S: Final = 4.0
AUTH_IO_TIMEOUT_S: Final = 5.0

MOOD_PRESET_WHITE: Final = "white"
MOOD_PRESET_WARM: Final = "warm"
MOOD_PRESET_CUSTOM: Final = "custom"
MOOD_PRESET_OPTIONS: Final[tuple[str, ...]] = (
    MOOD_PRESET_WHITE,
    MOOD_PRESET_WARM,
    MOOD_PRESET_CUSTOM,
)

FAULT_STATES: Final[dict[int, str]] = {
    ErrorCode.NONE: "none",
    ErrorCode.NOT_INITIALIZED: "not_initialized",
    ErrorCode.DEVICE_ERROR: "device_error",
    ErrorCode.TORQUE_OUTLIER: "torque_outlier",
    ErrorCode.OBJECT_DETECTED: "object_detected",
    ErrorCode.ESTOP_ACTIVATED: "estop_activated",
    ErrorCode.MAX_TORQUE_EXCEEDED: "max_torque_exceeded",
    ErrorCode.WALLY_START_ENV_ERROR: "start_env_error",
    ErrorCode.WALLY_SLIP_OCCURED: "slip_detected",
    ErrorCode.WALLY_TOF_ANGLE_ERROR: "angle_sensor_error",
}


@dataclass(frozen=True, slots=True)
class StagehandsModel:
    """Static capabilities of one Stagehands furniture model."""

    key: str
    label: str
    cover_key: str
    cover_translation_key: str
    cover_icon: str
    inverted_position: bool
    restore_channels: tuple[LightChannel, ...]
    all_brightness_checked_channels: tuple[LightChannel, ...]
    has_head_light: bool


CEILY: Final = StagehandsModel(
    key=MODEL_CEILY,
    label="Ceily",
    cover_key="lift",
    cover_translation_key="lift",
    cover_icon="mdi:arrow-up-down",
    inverted_position=True,
    restore_channels=(
        LightChannel.DIRECT,
        LightChannel.CEILING,
        LightChannel.HEAD,
        LightChannel.MOOD,
    ),
    all_brightness_checked_channels=(
        LightChannel.DIRECT,
        LightChannel.MOOD,
        LightChannel.HEAD,
    ),
    has_head_light=True,
)

WALLY: Final = StagehandsModel(
    key=MODEL_WALLY,
    label="Wally",
    cover_key="wall_bed",
    cover_translation_key="wall_bed",
    cover_icon="mdi:bed-outline",
    inverted_position=False,
    restore_channels=(
        LightChannel.DIRECT,
        LightChannel.MOOD,
    ),
    all_brightness_checked_channels=(
        LightChannel.DIRECT,
        LightChannel.MOOD,
    ),
    has_head_light=False,
)

MODELS: Final[dict[str, StagehandsModel]] = {
    MODEL_CEILY: CEILY,
    MODEL_WALLY: WALLY,
}


def classify_domain_name(name: str | None) -> str | None:
    """``DeviceType.Companion.fromDeviceName``: ``ceily`` first, then ``wally``, else ``None``."""
    if not name:
        return None
    low = name.lower()
    if "ceily" in low:
        return MODEL_CEILY
    if "wally" in low:
        return MODEL_WALLY
    return None


def classify_ble_name(name: str | None) -> str:
    """``A0.B`` classifier: ``wally`` first, ``ceily``, ``wall``, ``ceil``, fallback Ceily."""
    if not name:
        return MODEL_CEILY
    low = name.lower()
    if "wally" in low:
        return MODEL_WALLY
    if "ceily" in low:
        return MODEL_CEILY
    if "wall" in low:
        return MODEL_WALLY
    if "ceil" in low:
        return MODEL_CEILY
    return MODEL_CEILY


def resolve_model(variant: str | None, ble_name: str | None = None) -> StagehandsModel:
    """Resolve explicit variant first, falling back to Bluetooth name classification."""
    if variant in MODELS:
        return MODELS[variant]
    detected = classify_domain_name(ble_name)
    if detected is not None:
        return MODELS[detected]
    return MODELS[classify_ble_name(ble_name)]


def resolve_main_light_channels(
    model: StagehandsModel, device_position: float
) -> tuple[LightChannel, ...]:
    """``LightTypeKt.resolveCeilyMainLightTypes``: Ceily couples Direct and Ceiling by position."""
    if model.key != MODEL_CEILY:
        return (LightChannel.DIRECT,)
    if device_position <= 0.01:
        return (LightChannel.DIRECT,)
    if device_position >= 0.99:
        return (LightChannel.CEILING,)
    return (LightChannel.DIRECT, LightChannel.CEILING)
