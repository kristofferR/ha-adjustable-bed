"""OrmatekSmartBed scans by the shared Okin service, without a name filter."""

from ..codec.okin_nframe import SERVICE_UUID
from ..const import BED_TYPE_ORMATEK_SMARTBED
from ._hints import services

HINTS = services(SERVICE_UUID, bed_types={BED_TYPE_ORMATEK_SMARTBED})
