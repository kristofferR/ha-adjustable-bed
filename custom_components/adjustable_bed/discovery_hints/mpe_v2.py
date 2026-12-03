"""MPE Smart Bedding model names are candidates for explicit stock-app setup."""

from ..const import BED_TYPE_MPE_V2
from ..profiles.mpe_v2 import MODEL_SELECTORS
from ._hints import Case, Hint, names

HINTS: tuple[Hint, ...] = (
    names(
        *(selector for selectors in MODEL_SELECTORS.values() for selector in selectors),
        bed_types={BED_TYPE_MPE_V2},
        case=Case.EXACT,
        anywhere=True,
    ),
)
