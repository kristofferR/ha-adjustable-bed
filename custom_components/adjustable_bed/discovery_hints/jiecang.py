"""Jiecang G1 and G3 (Lierda receiver) discovery hints, shared with apps on those receivers."""

from ..const import (
    BED_TYPE_AVANTI_MOTION,
    BED_TYPE_DUROFLEX_WAVE,
    BED_TYPE_JIECANG,
    BED_TYPE_NEOMOTION,
    BED_TYPE_SMART_BED_LEA,
    BED_TYPE_VITAPUR_RISEPRO,
    COMFORT_MOTION_LIERDA3_SERVICE_UUID,
    COMFORT_MOTION_SERVICE_UUID,
)
from ._hints import Hint, services

_BOTH_SERVICES = {
    BED_TYPE_JIECANG, BED_TYPE_DUROFLEX_WAVE, BED_TYPE_NEOMOTION, BED_TYPE_AVANTI_MOTION, BED_TYPE_VITAPUR_RISEPRO,
}
# Smart Bed and Smart Bed LEA scan only for G1.
HINTS: tuple[Hint, ...] = (
    *services(COMFORT_MOTION_SERVICE_UUID, bed_types={*_BOTH_SERVICES, BED_TYPE_SMART_BED_LEA}),
    *services(COMFORT_MOTION_LIERDA3_SERVICE_UUID, bed_types=_BOTH_SERVICES),
)
