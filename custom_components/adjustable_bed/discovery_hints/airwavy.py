"""AirWavy is known by its name alone. Its service is shared with many other devices."""

from ..const import BED_TYPE_AIRWAVY
from ..profiles.airwavy import NAME
from ._hints import names

HINTS = (names(NAME, bed_types={BED_TYPE_AIRWAVY}, anywhere=True),)
