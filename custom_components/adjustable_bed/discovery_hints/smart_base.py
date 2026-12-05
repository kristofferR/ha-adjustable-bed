"""Packet-local names that offer explicit fixed W1 A8RM app choices."""

from ..const import BED_TYPE_BEDTECH_BED_CONTROL, BED_TYPE_SMART_BASE
from ..profiles.smart_base import (
    BEDTECH_NAMES,
    EASY_REST,
    EASY_REST_NAMES,
    NAME,
    SMART_BASE_SCAN_PREFIXES,
)
from ._hints import Case, Hint, names

HINTS: tuple[Hint, ...] = (
    names(NAME, bed_types={BED_TYPE_BEDTECH_BED_CONTROL}, packet_name_only=True),
    names(*SMART_BASE_SCAN_PREFIXES, bed_types={BED_TYPE_SMART_BASE}, case=Case.IGNORE_CASE, packet_name_only=True),
    names(EASY_REST.receiver_name, bed_types={EASY_REST.key}, packet_name_only=True),
    names(*BEDTECH_NAMES, bed_types={BED_TYPE_BEDTECH_BED_CONTROL}, case=Case.IGNORE_CASE, packet_name_only=True),
    names(*EASY_REST_NAMES, bed_types={EASY_REST.key}, case=Case.IGNORE_CASE, packet_name_only=True),
)
