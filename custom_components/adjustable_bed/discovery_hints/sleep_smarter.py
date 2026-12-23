"""Sleep Smarter accepts one exact name, which its manifest matcher finds as a prefix."""

from ..const import BED_TYPE_SLEEP_SMARTER
from ..profiles.sleep_smarter import NAME
from ._hints import names

HINTS = (names(NAME, bed_types={BED_TYPE_SLEEP_SMARTER}),)
