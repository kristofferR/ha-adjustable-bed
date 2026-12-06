"""Shipped controls and server defaults from Active Sleep 1.3.5."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec.active_sleep import CURRENT_HEIGHT, Posture
from ..execution import ExecutionCapabilities

AUTH_ID: Final = "active_sleep_auth_id"
FIRMNESS_MIN: Final = 1
FIRMNESS_MAX: Final = 10
# Manual slider labels mapped to the codec's zone names by the app's index order.
FIRMNESS_ZONES: Final = {
    "head": "head",
    "shoulder": "shoulder",
    "lower_back": "hip",
    "hip": "thigh",
    "knee": "calf",
    "heel": "feet",
}

# The app's server defaults (Content/device_template, downloaded 2026-12-06), which
# replace its offline fallback whenever it is online. Bed rows are (head, legs, height,
# tilt) by template id, chosen by the model the bed reports; 255 leaves an axis alone.
_GENERIC_BED_TEMPLATES: Final[tuple[Posture, ...]] = (
    (10, 0, 255, 255),
    (20, 30, 255, 255),
    (70, 10, 255, 255),
    (30, 0, 255, 255),
    (0, 20, 255, 255),
    (10, 10, 255, 255),
    (75, 0, 255, 255),
    (0, 0, 255, 255),
    (0, 0, 255, 255),
)
BED_TEMPLATES: Final[Mapping[int, tuple[Posture, ...]]] = {
    0: _GENERIC_BED_TEMPLATES,
    1: _GENERIC_BED_TEMPLATES,
    2: _GENERIC_BED_TEMPLATES,
    3: (
        (10, 0, CURRENT_HEIGHT, 0),
        (20, 30, CURRENT_HEIGHT, 0),
        (50, 14, CURRENT_HEIGHT, 10),
        (30, 0, CURRENT_HEIGHT, 0),
        (0, 20, CURRENT_HEIGHT, 0),
        (10, 10, CURRENT_HEIGHT, 0),
        (70, 6, CURRENT_HEIGHT, 10),
        (0, 0, CURRENT_HEIGHT, 0),
        (0, 0, CURRENT_HEIGHT, 0),
    ),
    4: _GENERIC_BED_TEMPLATES,
    5: (
        (10, 0, 255, 0),
        (20, 30, 255, 0),
        (40, 24, 255, 10),
        (30, 0, 255, 0),
        (0, 20, 255, 0),
        (10, 10, 255, 0),
        (60, 16, 255, 10),
        (0, 0, 255, 0),
        (0, 0, 255, 0),
        (0, 0, 255, 3),
    ),
}
# Mattress zones in codec.ZONES order for every model, with the mode the app sends
# for each template position.
MATTRESS_TEMPLATES: Final = (
    ((7, 7, 5, 7, 3, 3), 3),
    ((10, 10, 8, 10, 4, 4), 5),
    ((4, 4, 3, 4, 1, 1), 1),
    ((1, 1, 1, 1, 1, 1), 11),
    ((10, 10, 10, 10, 10, 10), 12),
)
# The two user templates can be refreshed by a live mattress report.
MATTRESS_TEMPLATE_SLOTS_BY_MODE: Final = {11: 3, 12: 4}


@dataclass(frozen=True, slots=True)
class ActiveSleepProfile:
    key: str = "active_sleep"
    interval_ms: int = 200
    manual_delay_ms: int = 50
    preset_delay_ms: int = 250
    # Server bed_response_timeout; the app's offline fallback is 50 ms.
    response_timeout_ms: int = 220
    no_change_ms: int = 2000
    reached_stop_ms: int = 1000
    # An axis has reached its target within less than this (upper/lower_bed_threshold).
    reach_margin: int = 2
    realtime_ms: int = 100
    # HA transport bounds, not bed timing or replay instructions.
    query_timeout_s: float = 5
    execution: ExecutionCapabilities = ExecutionCapabilities(hold="stream")


ACTIVE_SLEEP: Final = ActiveSleepProfile()
