"""Best Mattress Power Base scans case-sensitive names without a service filter."""

from ..const import BED_TYPE_BEST_MATTRESS_POWER
from ..profiles.best_mattress import SCAN_KEYWORDS
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(*SCAN_KEYWORDS, anywhere=True, bed_types={BED_TYPE_BEST_MATTRESS_POWER}),
)
