"""Kingsdown SleepSmart shares all three receiver names with other apps."""

from ..const import BED_TYPE_KINGSDOWN
from ..profiles.kingsdown import PUMP_NAME, REVERIE_NAME, ZEDBED_NAME
from ._hints import Case, NameHint, names

HINTS = (
    names(PUMP_NAME, REVERIE_NAME, bed_types={BED_TYPE_KINGSDOWN}, case=Case.IGNORE_CASE),
    NameHint(
        patterns=(ZEDBED_NAME,),
        bed_types=frozenset({BED_TYPE_KINGSDOWN}),
        case=Case.IGNORE_CASE,
        anywhere=True,
    ),
)
