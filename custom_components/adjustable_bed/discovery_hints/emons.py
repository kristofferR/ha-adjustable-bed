"""Advertised Emons Motion Bed service."""

from ..codec.emons import SERVICE_UUID
from ..const import BED_TYPE_EMONS
from ._hints import Hint, services

HINTS: tuple[Hint, ...] = services(SERVICE_UUID, bed_types={BED_TYPE_EMONS})
