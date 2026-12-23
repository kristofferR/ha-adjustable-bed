"""The bed's serial number fills the manufacturer record. Detection checks all of it."""

from ..const import BED_TYPE_MOK_PLANET
from ..profiles.mok_planet import COMPANY, DATA_START
from ._hints import manufacturer

HINTS = (manufacturer(COMPANY, data_start=DATA_START, bed_types={BED_TYPE_MOK_PLANET}),)
