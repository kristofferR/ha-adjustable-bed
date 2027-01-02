"""Reverie discovery hints: classic, Nightstand and PairLink."""

from ..const import (
    BED_TYPE_PURPLE_POWERBASE,
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_NIGHTSTAND,
    BED_TYPE_REVERIE_PAIRLINK,
    BED_TYPE_REVERIE_REMOTE,
    BED_TYPE_SERTA_MOTION_SIGNATURE,
    BED_TYPE_SKYE_NIGHTSTAND,
    REVERIE_NIGHTSTAND_SERVICE_UUID,
    REVERIE_PAIRLINK_SERVICE_UUID,
    REVERIE_SERVICE_UUID,
)
from ..profiles.purple_powerbase import SPECIFIC_NAMES as PURPLE_NAMES
from ..profiles.reverie_remote import NAME as REVERIE_REMOTE_NAME
from ..profiles.skye_nightstand import RECEIVERS as SKYE_NAMES
from ._hints import Hint, manufacturer, names, services

# PairLink advertisement records: either company key, payload starting 0xC0.
PAIRLINK_MANUFACTURER_IDS = frozenset({0xFFFF, 0x05B9})
PAIRLINK_MANUFACTURER_PREFIX = b"\xc0"

HINTS: tuple[Hint, ...] = (
    *services(REVERIE_SERVICE_UUID, bed_types={BED_TYPE_REVERIE, BED_TYPE_PURPLE_POWERBASE}),
    names(
        REVERIE_REMOTE_NAME,
        bed_types={BED_TYPE_REVERIE_REMOTE, BED_TYPE_SERTA_MOTION_SIGNATURE},
        connectable=True,
    ),
    *services(
        REVERIE_NIGHTSTAND_SERVICE_UUID,
        bed_types={BED_TYPE_REVERIE_NIGHTSTAND, BED_TYPE_PURPLE_POWERBASE},
    ),
    names(*SKYE_NAMES, bed_types={BED_TYPE_SKYE_NIGHTSTAND}, connectable=True),
    names(*PURPLE_NAMES, bed_types={BED_TYPE_PURPLE_POWERBASE}, connectable=True),
    *services(REVERIE_PAIRLINK_SERVICE_UUID, bed_types={BED_TYPE_REVERIE_PAIRLINK}),
    *(
        manufacturer(
            company_id,
            data_start=PAIRLINK_MANUFACTURER_PREFIX,
            bed_types={BED_TYPE_REVERIE_PAIRLINK},
        )
        for company_id in sorted(PAIRLINK_MANUFACTURER_IDS)
    ),
)
