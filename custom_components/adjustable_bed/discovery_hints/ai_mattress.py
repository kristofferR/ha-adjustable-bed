"""The Android scan also admits short prefixes. HA indexes three literal characters."""

from ..const import BED_TYPE_AI_MATTRESS
from ..profiles.ai_mattress import SCAN_PREFIXES
from ..profiles.sensai import SERVICE
from ._hints import Case, Hint, names, services

HINTS: tuple[Hint, ...] = (
    names(
        *(p for p in SCAN_PREFIXES if len(p) >= 3),
        "M61",
        "M62",
        "M63",
        "M64",
        "M65",
        "M66",
        "M67",
        "M68",
        "M69",
        "T21",
        *(f"D{series}{i}" for series in (2, 3) for i in range(1, 9)),
        "D M",
        case=Case.IGNORE_CASE,
        bed_types={BED_TYPE_AI_MATTRESS},
    ),
    *services(SERVICE, bed_types={BED_TYPE_AI_MATTRESS}, connectable=True),
)
