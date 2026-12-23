"""Mattress receivers of the Glamour apps. HEKA uses some of the same names."""

from ..const import BED_TYPE_FITBED, BED_TYPE_GLAMOUR_SMART_BED, BED_TYPE_MLS_SLEEP
from ..profiles.fitbed import PREFIXES
from ._hints import NameHint

HINTS = (
    NameHint(patterns=tuple(PREFIXES), bed_types=frozenset({BED_TYPE_FITBED})),
    NameHint(
        patterns=("ATL-", "ATR-", "AIL-", "AIR-", "AL-", "AR-"),
        bed_types=frozenset({BED_TYPE_GLAMOUR_SMART_BED}),
    ),
    NameHint(patterns=("ML-", "MR-"), bed_types=frozenset({BED_TYPE_MLS_SLEEP})),
)
