"""The GhostBed Massage Topper app's one scan rule: a case-sensitive part of the name."""

from ..const import BED_TYPE_GHOSTBED_TOPPER
from ..profiles.ghostbed_topper import NAME
from ._hints import names

HINTS = (names(NAME, bed_types={BED_TYPE_GHOSTBED_TOPPER}, anywhere=True),)
