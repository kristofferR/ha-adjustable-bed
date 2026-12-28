"""Moteck Bed Control scans for one service, whose UUID spells MoteckAdv01-JMCF."""

from ..codec.moteck_bed_control import ADVERTISED
from ..const import BED_TYPE_MOTECK_BED_CONTROL
from ._hints import services

HINTS = services(ADVERTISED, bed_types={BED_TYPE_MOTECK_BED_CONTROL})
