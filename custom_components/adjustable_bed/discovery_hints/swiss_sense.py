"""Spirit Adaptix, Swiss Sense, OCTO-Intelligent Home and PMT receivers.

The apps' other name token, DA1458, is the default name of a Bluetooth chip that
countless devices share, so only the receiver's service starts discovery for it.
"""

from ..const import (
    BED_TYPE_OCTO_INTELLIGENT_HOME,
    BED_TYPE_PMT,
    BED_TYPE_SWISS_SENSE,
    OCTO_STAR2_SERVICE_UUID,
)
from ._hints import Case, names, services

_STAR2_APPS = frozenset({BED_TYPE_SWISS_SENSE, BED_TYPE_OCTO_INTELLIGENT_HOME, BED_TYPE_PMT})

HINTS = (
    *services(OCTO_STAR2_SERVICE_UUID, bed_types=_STAR2_APPS),
    names("XTC", case=Case.FOLD, anywhere=True, bed_types=_STAR2_APPS),
)
