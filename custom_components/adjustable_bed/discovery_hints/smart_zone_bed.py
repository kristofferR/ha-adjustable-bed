"""Case-sensitive app scan prefixes, offered as an explicit setup choice."""

from ..const import BED_TYPE_SMART_ZONE_BED
from ..profiles.smart_zone_bed import MODELS
from ._hints import names

HINTS = (names(*MODELS, bed_types={BED_TYPE_SMART_ZONE_BED}),)
