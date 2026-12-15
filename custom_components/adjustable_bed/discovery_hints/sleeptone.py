"""Shared services can suggest the app. Only its exact name prefix picks BOX24."""

from ..const import BED_TYPE_SLEEPTONE
from ..profiles.sleeptone import PREFIX, TRANSPORTS
from ._hints import names, services

HINTS = (
    names(PREFIX, bed_types={BED_TYPE_SLEEPTONE}, device_name_only=True, connectable=True),
    *services(TRANSPORTS["box15"].write_service, bed_types={BED_TYPE_SLEEPTONE}),
    *services(TRANSPORTS["box24"].write_service, bed_types={BED_TYPE_SLEEPTONE}, connectable=True),
)
