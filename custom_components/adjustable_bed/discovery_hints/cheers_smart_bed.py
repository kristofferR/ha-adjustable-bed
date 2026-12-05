"""Name prefixes from the CHEERS Smart Bed app's receiver picker."""

from ..const import BED_TYPE_CHEERS_SMART_BED
from ..profiles.cheers_receivers import MATTRESS_NAME_PREFIXES
from ..profiles.cheers_smart_bed import STORAGE_101_UNIQUE_PREFIX
from ._hints import Case, Hint, names

# The two CHEERS apps share the same prefixes. Keep their manifest gates
# identical while each picker applies its own name rules.
HINTS: tuple[Hint, ...] = (
    names(
        *MATTRESS_NAME_PREFIXES,
        bed_types={BED_TYPE_CHEERS_SMART_BED},
        case=Case.IGNORE_CASE,
        connectable=True,
    ),
    names(STORAGE_101_UNIQUE_PREFIX, bed_types={BED_TYPE_CHEERS_SMART_BED}, connectable=True),
)
