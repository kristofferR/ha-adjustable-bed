"""Auping Connect looks for this case-sensitive text anywhere in the Bluetooth name."""

from ..const import BED_TYPE_AUPING
from ..profiles.auping import NAME
from ._hints import names

HINTS = (names(NAME, bed_types={BED_TYPE_AUPING}, anywhere=True),)
