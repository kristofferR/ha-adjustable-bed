"""Case-sensitive app scan prefixes, offered as an explicit setup choice."""

from ..const import BED_TYPE_SAATVA_SOLAIRE, BED_TYPE_SMART_ZONE_BED
from ..profiles.smart_zone_bed import MODELS, SOLAIRE_PREFIX
from ._hints import names

HINTS = (
    names(*MODELS, bed_types={BED_TYPE_SMART_ZONE_BED}),
    names(SOLAIRE_PREFIX, device_name_only=True, bed_types={BED_TYPE_SAATVA_SOLAIRE}),
)
