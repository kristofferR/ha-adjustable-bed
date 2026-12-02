"""Only faceplate prefixes with an admitted MLILY 1.0.3 profile."""

from ..const import BED_TYPE_MLILY_CLASSIC
from ..profiles.mlily_classic import DISCOVERY_PREFIXES
from ._hints import Case, names

HINTS = (names(*DISCOVERY_PREFIXES, bed_types={BED_TYPE_MLILY_CLASSIC}, case=Case.IGNORE_CASE),)
