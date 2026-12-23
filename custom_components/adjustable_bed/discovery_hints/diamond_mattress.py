"""Diamond Mattress lists every device whose name starts with QRRM, in any case."""

from ..const import BED_TYPE_DIAMOND_MATTRESS
from ..profiles.diamond_mattress import NAME_PREFIX
from ._hints import Case, names

HINTS = (names(NAME_PREFIX, bed_types={BED_TYPE_DIAMOND_MATTRESS}, case=Case.IGNORE_CASE),)
