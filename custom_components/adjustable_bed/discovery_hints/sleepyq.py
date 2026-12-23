"""SleepyQ (星港智能) beds by the one name prefix the app lists.

Its services are shared with other beds, so they are no hints.
"""

from ..const import BED_TYPE_SLEEPYQ
from ..profiles.sleepyq import PREFIX
from ._hints import names

HINTS = (names(PREFIX, bed_types={BED_TYPE_SLEEPYQ}),)
