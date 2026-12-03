"""Taly Sleep's ordinary home scanner name prefixes."""

from ..const import BED_TYPE_TALY
from ._hints import Case, names

HINTS = (
    names(
        "TL-B-*",
        "TL-A-*",
        "TL-Q-*",
        "TL-W-*",
        "C1-1-*",
        "C1-2-*",
        bed_types={BED_TYPE_TALY},
        case=Case.IGNORE_CASE,
        connectable=True,
    ),
)
