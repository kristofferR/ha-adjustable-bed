"""Spirit Adaptix and Swiss Sense receivers.

The apps' other name token, DA1458, is the default name of a Bluetooth chip that
countless devices share, so only the receiver's service starts discovery for it.
"""

from ..const import BED_TYPE_SWISS_SENSE, OCTO_STAR2_SERVICE_UUID
from ._hints import Case, names, services

HINTS = (
    *services(OCTO_STAR2_SERVICE_UUID, bed_types={BED_TYPE_SWISS_SENSE}),
    names("XTC", case=Case.FOLD, anywhere=True, bed_types={BED_TYPE_SWISS_SENSE}),
)
