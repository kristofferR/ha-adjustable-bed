"""Aminach Control scan terms offer the app as a setup candidate."""

from ..const import BED_TYPE_AMINACH_CONTROL
from ..profiles.aminach_control import SCAN_TERMS
from ._hints import names

HINTS = (
    names(*SCAN_TERMS, bed_types=(BED_TYPE_AMINACH_CONTROL,), anywhere=True, packet_name_only=True),
)
