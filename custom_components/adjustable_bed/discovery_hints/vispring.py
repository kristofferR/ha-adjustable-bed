"""Offer Vispring as an explicit app choice alongside shared Okin receivers."""

from ..const import BED_TYPE_VISPRING
from ..profiles.vispring import SERVICE
from ._hints import services

HINTS = services(SERVICE, bed_types={BED_TYPE_VISPRING})
