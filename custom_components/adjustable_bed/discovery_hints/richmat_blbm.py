"""Bluetooth local names shared by the two 智能床遥控器 layouts."""

from ..const import BED_TYPE_RICHMAT_CLASSIC_APPS
from ..profiles.richmat_blbm import SCAN_PREFIXES
from ._hints import Case, names

_BED_TYPES = {BED_TYPE_RICHMAT_CLASSIC_APPS}
SHARED_PREFIXES = ("WARM", "WORM")
BLBM_NAME = names(
    *(prefix for prefix in SCAN_PREFIXES if prefix not in SHARED_PREFIXES),
    bed_types=_BED_TYPES, case=Case.IGNORE_CASE, packet_name_only=True,
)
BLBM_SHARED_NAME = names(
    *SHARED_PREFIXES, bed_types=_BED_TYPES, case=Case.IGNORE_CASE,
    packet_name_only=True, manifest=False,
)
HINTS = (
    BLBM_NAME,
    names(*SHARED_PREFIXES, bed_types=_BED_TYPES, packet_name_only=True),
    BLBM_SHARED_NAME,
)
