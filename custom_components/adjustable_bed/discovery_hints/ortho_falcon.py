"""The shared OKIN-BLE name used by the Ortho Falcon and Titan apps."""

from ..const import ORTHO_APP_BED_TYPES
from ..profiles.ortho_falcon import SCAN_NAME
from ._hints import Case, Hint, names

HINTS: tuple[Hint, ...] = (
    names(
        SCAN_NAME,
        bed_types=set(ORTHO_APP_BED_TYPES),
        case=Case.IGNORE_CASE,
        anywhere=True,
        connectable=True,
    ),
)
