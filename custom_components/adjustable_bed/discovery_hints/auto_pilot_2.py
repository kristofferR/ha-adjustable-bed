"""The app scans by name. Mattress services alone do not identify it."""

from ..const import BED_TYPE_AUTO_PILOT_2
from ..profiles.auto_pilot_2 import PREFIXES
from ._hints import names

HINTS = (names(*PREFIXES, bed_types={BED_TYPE_AUTO_PILOT_2}),)
