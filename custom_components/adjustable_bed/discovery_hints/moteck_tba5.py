"""MOTECK app scan hints for explicit selection."""

from ..const import BED_TYPE_MOTECK_TBA5
from ..profiles.moteck_tba5 import SCAN_PREFIXES
from ._hints import NameHint

HINTS = (NameHint(patterns=SCAN_PREFIXES, bed_types=frozenset({BED_TYPE_MOTECK_TBA5})),)
