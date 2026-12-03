"""Name prefixes from the CHEERS Smart Bed app's receiver picker."""

from ..const import BED_TYPE_CHEERS_SMART_BED
from ..profiles.cheers_smart_bed import NAME_PREFIXES
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (names(*NAME_PREFIXES, bed_types={BED_TYPE_CHEERS_SMART_BED}),)
