"""Axis's unselected nearby scan prefix. It is shared with other KSBT apps."""

from ..const import BED_TYPE_AXIS
from ..profiles.axis import NAME_PREFIX
from ._hints import names

HINTS = (names(NAME_PREFIX, bed_types={BED_TYPE_AXIS}, connectable=True),)
