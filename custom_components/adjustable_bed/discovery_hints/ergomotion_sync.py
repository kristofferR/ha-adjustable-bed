"""Ergomotion Sync discovers these case-sensitive platform Bluetooth names."""

from ..const import BED_TYPE_ERGOMOTION_SYNC
from ..profiles.ergomotion_sync import PREFIXES
from ._hints import names

HINTS = (names(*PREFIXES, bed_types={BED_TYPE_ERGOMOTION_SYNC}, device_name_only=True, connectable=True),)
