"""Name prefixes from the CHEERS Smart Bed app's receiver picker."""

from ..const import BED_TYPE_CHEERS_SMART_BED
from ..profiles.cheers_receivers import MATTRESS_NAME_PREFIXES
from ..profiles.cheers_smart_bed import STORAGE_101_UNIQUE_PREFIX
from ._hints import Case, Hint, names

# Share the prefixes across CHEERS apps. Exact "012" stays in the picker
# because a manifest prefix would also match unrelated names like "0120".
HINTS: tuple[Hint, ...] = (
    names(
        *MATTRESS_NAME_PREFIXES,
        bed_types={BED_TYPE_CHEERS_SMART_BED},
        case=Case.IGNORE_CASE,
        connectable=True,
    ),
    names(STORAGE_101_UNIQUE_PREFIX, bed_types={BED_TYPE_CHEERS_SMART_BED}, connectable=True),
)
