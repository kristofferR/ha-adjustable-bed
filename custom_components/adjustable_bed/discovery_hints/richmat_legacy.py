"""Shared Nordic service; it cannot choose between the legacy apps."""

from ..const import NORDIC_UART_SERVICE_UUID, RICHMAT_LEGACY_BED_TYPES
from ._hints import Hint, services

HINTS: tuple[Hint, ...] = services(
    NORDIC_UART_SERVICE_UUID, bed_types=RICHMAT_LEGACY_BED_TYPES, connectable=True
)
