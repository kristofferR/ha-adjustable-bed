"""Shared Bluetooth name prefixes from the Meisemobell app's scan filter."""

from ..const import BED_TYPE_MEISEMOBELL
from ..profiles.meisemobell import NAME_PREFIXES
from ._hints import Case, names

HINTS = (
    names(
        *NAME_PREFIXES,
        case=Case.IGNORE_CASE,
        bed_types={BED_TYPE_MEISEMOBELL},
        manifest=False,
    ),
)
