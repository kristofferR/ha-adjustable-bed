"""SIMMONS+ scan names. Other Keeson apps list them too, so they only offer the app."""

from ..const import BED_TYPE_SIMMONS_PLUS
from ..profiles.simmons_plus import NAME_PREFIXES
from ._hints import names

HINTS = (names(*NAME_PREFIXES, bed_types={BED_TYPE_SIMMONS_PLUS}, connectable=True),)
