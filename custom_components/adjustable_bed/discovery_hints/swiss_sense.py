"""Spirit Adaptix, Swiss Sense and OCTO-Intelligent Home receivers.

The apps' other name token, DA1458, is the default name of a Bluetooth chip that
countless devices share, so only the receiver's service starts discovery for it.
"""

from ..const import BED_TYPE_OCTO_INTELLIGENT_HOME, BED_TYPE_SWISS_SENSE, OCTO_STAR2_SERVICE_UUID
from ._hints import Case, names, services

_BED_TYPES = {BED_TYPE_SWISS_SENSE, BED_TYPE_OCTO_INTELLIGENT_HOME}

HINTS = (
    *services(OCTO_STAR2_SERVICE_UUID, bed_types=_BED_TYPES),
    names("XTC", case=Case.FOLD, anywhere=True, bed_types=_BED_TYPES),
)
