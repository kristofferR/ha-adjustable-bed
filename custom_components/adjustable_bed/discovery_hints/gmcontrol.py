"""GM Bed Control lists devices by the first four characters alone."""

from ..const import BED_TYPE_GMCONTROL
from ..profiles.gmcontrol import CHOICES
from ._hints import Case, names

HINTS = (names(*CHOICES, bed_types={BED_TYPE_GMCONTROL}, case=Case.IGNORE_CASE),)
