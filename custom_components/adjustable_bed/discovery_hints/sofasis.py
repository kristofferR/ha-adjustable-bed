"""Sofasis main units, whose Bluetooth name both apps read in any case."""

from ..const import BED_TYPE_SOFASIS_HOME
from ..profiles.sofasis import NAME
from ._hints import Case, names

HINTS = (names(NAME, case=Case.IGNORE_CASE, bed_types={BED_TYPE_SOFASIS_HOME}),)
