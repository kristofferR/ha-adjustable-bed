"""Stareep lists a bed by name only, so the names are the whole scan rule."""

from ..const import BED_TYPE_STAREEP
from ..profiles.stareep import NAME_PREFIXES
from ._hints import names

HINTS = (names(*NAME_PREFIXES, bed_types={BED_TYPE_STAREEP}),)
