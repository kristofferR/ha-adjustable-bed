"""Stareep lists a bed by name only, so the names are the whole scan rule."""

from ..const import BED_TYPE_STAREEP
from ..profiles.stareep import BRAND_PREFIXES, CODE_PREFIXES
from ._hints import Case, names

HINTS = (
    names(*BRAND_PREFIXES, bed_types={BED_TYPE_STAREEP}, case=Case.FOLD),
    names(*CODE_PREFIXES, bed_types={BED_TYPE_STAREEP}),
)
