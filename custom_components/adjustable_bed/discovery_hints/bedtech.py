"""BedTech discovery hints."""

from ..codec import cheerssleep as ee
from ..const import BED_TYPE_BEDTECH, BEDTECH_SERVICE_UUID
from ._hints import Hint, services

HINTS: tuple[Hint, ...] = services(
    BEDTECH_SERVICE_UUID, ee.SERVICE, ee.WRITE, ee.NOTIFY,
    bed_types={BED_TYPE_BEDTECH},
)
