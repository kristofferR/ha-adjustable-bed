"""Packet-local names that offer explicit fixed W1 A8RM app choices."""

from ..const import BED_TYPE_BEDTECH_BED_CONTROL, BED_TYPE_SMART_BASE
from ..profiles.smart_base import EASY_REST, NAME
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(NAME, bed_types={BED_TYPE_SMART_BASE, BED_TYPE_BEDTECH_BED_CONTROL}, packet_name_only=True),
    names(EASY_REST.receiver_name, bed_types={EASY_REST.key}, packet_name_only=True),
)
