"""Aeroflex's case-sensitive scan substring suggests an app choice."""

from ..const import BED_TYPE_AEROFLEX
from ..profiles.aeroflex import SCAN_NAME
from ._hints import names

HINTS = (names(SCAN_NAME, bed_types=(BED_TYPE_AEROFLEX,), anywhere=True),)
