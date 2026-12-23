"""Bevmarks lists every device whose name holds Loctek's shared receiver name."""

from ..const import BED_TYPE_BEVMARKS
from ..profiles.bevmarks import NAME
from ._hints import names

HINTS = (names(NAME, bed_types={BED_TYPE_BEVMARKS}, anywhere=True, connectable=True),)
