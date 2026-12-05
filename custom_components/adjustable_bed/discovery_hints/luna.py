"""Distinct Luna mattress services admit discovery. Shared signals are candidates."""

from ..const import BED_TYPE_LUNA
from ..profiles.luna import MEIMENG_SERVICE, OKIN_SERVICE, SINO_SERVICE
from ._hints import Hint, services

HINTS: tuple[Hint, ...] = (*services(
    MEIMENG_SERVICE, OKIN_SERVICE, SINO_SERVICE, bed_types={BED_TYPE_LUNA}, connectable=True,
),)
