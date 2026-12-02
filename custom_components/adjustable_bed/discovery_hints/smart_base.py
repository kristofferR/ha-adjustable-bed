"""The packet-local A8RM name offers both explicit app choices."""

from ..const import BED_TYPE_BEDTECH_BED_CONTROL, BED_TYPE_SMART_BASE
from ..profiles.smart_base import NAME
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(NAME, bed_types={BED_TYPE_SMART_BASE, BED_TYPE_BEDTECH_BED_CONTROL}, packet_name_only=True),
)
