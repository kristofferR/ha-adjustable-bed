"""蕾丝智慧睡眠V8 names a bed by its serial number. Detection checks the length between the parts.

The app also lists every other name that starts with ``EC``, which says nothing about a bed.
"""

from ..const import BED_TYPE_LEISI
from ..profiles.leisi import NAMES
from ._hints import names

HINTS = (names(*NAMES, bed_types={BED_TYPE_LEISI}),)
