"""Aeroflex candidates use the existing Nordic UART discovery trigger."""

from ..const import BED_TYPE_AEROFLEX, RICHMAT_NORDIC_SERVICE_UUID
from ._hints import services

HINTS = services(RICHMAT_NORDIC_SERVICE_UUID, bed_types={BED_TYPE_AEROFLEX}, connectable=True)
