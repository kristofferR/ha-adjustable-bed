"""Lenart's wall bed has one exact name, which its manifest matcher finds as a prefix.

The app also accepts the name of a phone model. That is a developer leftover,
so it is no hint.
"""

from ..const import BED_TYPE_LENART_WALL_BED
from ..profiles.lenart_wall_bed import NAME
from ._hints import names

HINTS = (names(NAME, bed_types={BED_TYPE_LENART_WALL_BED}),)
