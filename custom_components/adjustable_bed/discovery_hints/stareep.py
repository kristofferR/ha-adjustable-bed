"""Stareep lists a bed by name only, so the names are the whole scan rule."""

from ..const import BED_TYPE_STAREEP
from ..profiles.stareep import BRAND_PREFIX, CHINESE_PREFIXES, CODE_PREFIXES
from ._hints import Case, names

HINTS = (
    names(BRAND_PREFIX, bed_types={BED_TYPE_STAREEP}, case=Case.FOLD),
    names(*CHINESE_PREFIXES, bed_types={BED_TYPE_STAREEP}, case=Case.IGNORE_CASE),
    names(*CODE_PREFIXES, bed_types={BED_TYPE_STAREEP}),
)
