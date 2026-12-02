"""Shared Lierda receiver discovery hints."""

from ..const import (
    BED_TYPE_COMFORT_MOTION,
    BED_TYPE_DUROFLEX_WAVE,
    COMFORT_MOTION_LIERDA3_SERVICE_UUID,
    COMFORT_MOTION_SERVICE_UUID,
)
from ._hints import Hint, services

HINTS: tuple[Hint, ...] = services(
    COMFORT_MOTION_SERVICE_UUID,
    COMFORT_MOTION_LIERDA3_SERVICE_UUID,
    bed_types={BED_TYPE_COMFORT_MOTION, BED_TYPE_DUROFLEX_WAVE},
)
