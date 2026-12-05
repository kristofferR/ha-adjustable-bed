"""App listing prefixes shared by two explicit MOTECK adapter profiles."""

from ..profiles.moteck_tba3 import PROFILES, SCAN_PREFIXES
from ._hints import NameHint

HINTS = (NameHint(patterns=SCAN_PREFIXES, bed_types=frozenset(PROFILES)),)
