"""Case-sensitive Sealy Smart Life China app candidates."""

from ..const import BED_TYPE_SEALY_SMART_LIFE
from ..profiles.sealy_smart_life import PREFIXES
from ._hints import names

HINTS = (names(*PREFIXES, bed_types={BED_TYPE_SEALY_SMART_LIFE}, connectable=True),)
