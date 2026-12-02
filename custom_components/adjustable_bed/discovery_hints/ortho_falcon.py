"""The shared OKIN-BLE name used by the Ortho Falcon app."""

from ..const import BED_TYPE_ORTHO_FALCON, BED_TYPE_ORTHO_FALCON_102
from ..profiles.ortho_falcon import SCAN_NAME
from ._hints import Case, Hint, names

HINTS: tuple[Hint, ...] = (
    names(
        SCAN_NAME,
        bed_types={BED_TYPE_ORTHO_FALCON, BED_TYPE_ORTHO_FALCON_102},
        case=Case.IGNORE_CASE,
        anywhere=True,
        connectable=True,
    ),
)
