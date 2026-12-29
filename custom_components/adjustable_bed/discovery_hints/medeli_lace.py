"""Common spellings that let Home Assistant offer the two iPhone app routes."""

from ..const import BED_TYPE_LACE_SMART_BED, BED_TYPE_MEDELI
from ._hints import Case, names

HINTS = (
    names(
        "MDL-2M",
        "MDL-3M",
        "MDL2M",
        "MDL3M",
        "MDL 2M",
        "MDL 3M",
        bed_types={BED_TYPE_MEDELI},
        case=Case.IGNORE_CASE,
    ),
    names(
        "LS-2M",
        "LS-3M",
        "LS2M",
        "LS3M",
        "LS 2M",
        "LS 3M",
        bed_types={BED_TYPE_LACE_SMART_BED},
        case=Case.IGNORE_CASE,
    ),
    names(
        "AI-THINKER",
        "AITHINKER",
        "AI THINKER",
        bed_types={BED_TYPE_MEDELI, BED_TYPE_LACE_SMART_BED},
        case=Case.IGNORE_CASE,
    ),
)
