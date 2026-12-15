"""Limoss discovery hints."""

from ..const import (
    BED_TYPE_CARESSE_LIMOSS,
    BED_TYPE_LIMOSS,
    BED_TYPE_STAWETT_REMOTE,
    LIMOSS_SERVICE_UUID,
)
from ..profiles.limoss import KEYBOARD_SCAN_NAME
from ._hints import Hint, names, services

HINTS: tuple[Hint, ...] = (
    *services(LIMOSS_SERVICE_UUID, bed_types={BED_TYPE_LIMOSS}),
    names("LIMOSS", "STAWETT", bed_types={BED_TYPE_LIMOSS}),
    names(KEYBOARD_SCAN_NAME, bed_types={BED_TYPE_CARESSE_LIMOSS, BED_TYPE_STAWETT_REMOTE}, anywhere=True),
)
