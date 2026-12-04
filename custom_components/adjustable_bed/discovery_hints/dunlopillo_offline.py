"""Shared scan signals for the Dunlopillo app's offline layout."""

from ..const import BED_TYPE_DUNLOPILLO_OFFLINE
from ._hints import Hint, ManufacturerHint, ServiceHint

SCAN_COMPANY = 0x066B
SCAN_SERVICE = "0000180a-0000-1000-8000-00805f9b34fb"
_TYPES = frozenset({BED_TYPE_DUNLOPILLO_OFFLINE})
HINTS: tuple[Hint, ...] = (
    ServiceHint(uuid=SCAN_SERVICE, bed_types=_TYPES),
    ManufacturerHint(company_id=SCAN_COMPANY, bed_types=_TYPES),
)
