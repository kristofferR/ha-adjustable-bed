"""Vibradorm discovery hints."""

from ..const import (
    BED_TYPE_VIBRADORM,
    MANUFACTURER_ID_VIBRADORM,
    VIBRADORM_SECONDARY_SERVICE_UUID,
    VIBRADORM_SERVICE_UUID,
)
from ..profiles.vibradorm import REVISION_3_COMPANY, REVISION_3_MARKER
from ._hints import Hint, manufacturer, names, services

HINTS: tuple[Hint, ...] = (
    *services(
        VIBRADORM_SERVICE_UUID, VIBRADORM_SECONDARY_SERVICE_UUID, bed_types={BED_TYPE_VIBRADORM}
    ),
    manufacturer(MANUFACTURER_ID_VIBRADORM, bed_types={BED_TYPE_VIBRADORM}),
    # Older control boxes use the test company ID with their own marker.
    manufacturer(
        REVISION_3_COMPANY, bed_types={BED_TYPE_VIBRADORM}, data_start=REVISION_3_MARKER
    ),
    names("VMAT", bed_types={BED_TYPE_VIBRADORM}),
)
