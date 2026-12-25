"""Stagehands (Ceily and Wally) scans by unique LED service UUID or model name."""

from ..codec import stagehands as codec
from ..const import BED_TYPE_STAGEHANDS
from ..profiles import stagehands as app
from ._hints import Case, Hint, names, services

HINTS: tuple[Hint, ...] = (
    *services(codec.LED_SERVICE, bed_types={BED_TYPE_STAGEHANDS}),
    names(
        *app.NAME_TOKENS,
        bed_types={BED_TYPE_STAGEHANDS},
        case=Case.IGNORE_CASE,
        anywhere=True,
    ),
)
