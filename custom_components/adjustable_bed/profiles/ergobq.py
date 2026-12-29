"""ErgoBQ electric-bed app profiles."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from ..codec import ergobq as codec
from ..execution import ExecutionCapabilities

LEGACY_PRODUCTS: Final = {
    "txbazdssmqcnndfc": "ErgoBQ BED (product c)",
    "txbazdssmqcnndfd": "ErgoBQ BED (product d)",
}
PRODUCT_LAYOUTS: Final[dict[str, tuple[str, tuple[int, ...]]]] = {
    "txbazdssmqcnndfc": ("Head, legs, headrest and waist (BED_12B)", (1, 2, 3, 4)),
    "txbazdssmqcnndfd": ("Head, legs and headrest (BED_13B)", (1, 2, 3)),
    "txbazdssmqcnndfe": ("Head, legs and waist", (1, 2, 4)),
    "txbazdssmqcnndff": ("Head and legs", (1, 2)),
}
CURRENT_PRODUCTS: Final = {key: label for key, (label, _) in PRODUCT_LAYOUTS.items()}
SCAN_NAMES: Final = ("BSQ", "MindLax")
SERIAL: Final = "ergobq_serial"
STAMP: Final = "ergobq_stamp"
SCENES: Final = {
    "flat": 0,
    "tv": 1,
    "zero_g": 2,
    "sleep_aid": 3,
    "memory_1": 4,
    "memory_2": 5,
    "yoga": 6,
    "reading": 7,
}
SCENE_NAMES: Final = {"sleep_aid": "Anti-snore"}  # The app's screens. Its code says sleep aid.
MODES: Final = ("wave", "pulse", "continuous", "intermittent")
AXES: Final = {1: ("head", 65), 2: ("legs", 45), 3: ("motor_3", 35), 4: ("waist", 145)}
# Frozen P1 action bounds: DP12/14 countdown 0..60, DP53 auto-off 0..120.
# Zero is a duration value, not evidence of a massage/light power-off command.
MASSAGE_TIMER_OPTIONS: Final = tuple(f"{minutes} min" for minutes in range(61))
LIGHT_TIMER_OPTIONS: Final = tuple(f"{minutes} min" for minutes in range(121))


@dataclass(frozen=True, slots=True)
class ErgoBQProfile:
    key: str = "bed"
    execution: ExecutionCapabilities = ExecutionCapabilities(hold="latched")
    auth_timeout: float = 30
    metadata_timeout: float = 10
    unlink_timeout: float = 6
    response_timeout: float = 1
    write_timeout: float = 5
    attempts: int = 3
    retry_delay: float = 1
    notify_settle: float = 0.5
    feature_delay: float = 0.5
    state_delay: float = 2
    position_timeout: float = 0.5
    schedule_refresh_delay: float = 1


PROFILE: Final = ErgoBQProfile()


def _legacy_axes(serial: str) -> tuple[int, ...]:
    if not serial.strip():
        return (1, 2)
    data = bytes.fromhex(serial.strip())
    if len(data) != 6:
        raise ValueError("Expected the six-byte manufacturer serial")
    return (1, 2, 3, 4) if data[4] == 4 else (1, 2)


def axes_for(data: Mapping[str, Any], *, current: bool) -> tuple[int, ...]:
    if current:
        # Only setup accepts product IDs. This is the app's layout lookup
        # fallback inside an already selected electric-bed route.
        layout = PRODUCT_LAYOUTS.get(data.get("product_type"))
        return layout[1] if layout is not None else (1, 2, 3)
    return _legacy_axes(data.get(SERIAL, ""))


def product(service_data: bytes, name: str | None = None) -> str | None:
    if name == "MindLax":
        return None
    try:
        value = service_data[:16].decode("utf-8")
    except UnicodeDecodeError:
        return None
    return value if value in PRODUCT_LAYOUTS else None


def validate_setup(data: Mapping[str, Any], *, current: bool = False) -> dict[str, str]:
    errors: dict[str, str] = {}
    if data.get("product_type") not in (CURRENT_PRODUCTS if current else LEGACY_PRODUCTS):
        errors["product_type"] = "ergobq_identity"
    if not current:
        try:
            _legacy_axes(data.get(SERIAL, ""))
        except ValueError, TypeError, AttributeError:
            errors[SERIAL] = "ergobq_identity"
    try:
        codec.auth(data.get(STAMP, ""))
    except ValueError, AttributeError:
        errors[STAMP] = "ergobq_identity"
    return errors
