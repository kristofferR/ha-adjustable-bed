"""Okin discovery hints: the shared 62741523 service, receivers and CB24."""

from ..const import (
    BED_TYPE_CALMA,
    BED_TYPE_CUSTOMATIC_DEMO,
    BED_TYPE_EASY_REST,
    BED_TYPE_IFIT,
    BED_TYPE_IFIT_TRANSFORMER,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_OKIN_7BYTE,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_POWER_BOB_ULTRA,
    BED_TYPE_RESIDENT,
    BED_TYPE_RIZE_CONTEMPO_III,
    BED_TYPE_RIZE_REMEDY_II,
    BED_TYPE_SHUDA,
    MANUFACTURER_ID_OKIN,
    NORDIC_UART_SERVICE_UUID,
    OKIMAT_SERVICE_UUID,
)
from ..profiles.customatic_demo import NAME_PREFIX
from ..profiles.ifit import NAME_PREFIX as IFIT_NAME_PREFIX
from ..profiles.rize_contempo_iii import NAME_FRAGMENT
from ._hints import SMARTBED, Case, Hint, manufacturer, names, services

HINTS: tuple[Hint, ...] = (
    names(
        IFIT_NAME_PREFIX, bed_types={BED_TYPE_IFIT}, case=Case.IGNORE_CASE,
        device_name_only=True,
    ),
    names(
        NAME_FRAGMENT,
        bed_types={BED_TYPE_RIZE_CONTEMPO_III, BED_TYPE_POWER_BOB_ULTRA, BED_TYPE_IFIT_TRANSFORMER},
        anywhere=True, packet_name_only=True,
    ),
    names(*SMARTBED, bed_types={BED_TYPE_EASY_REST}, connectable=True),
    names(NAME_PREFIX.upper(), case=Case.FOLD, bed_types={BED_TYPE_RIZE_REMEDY_II, BED_TYPE_CUSTOMATIC_DEMO}),
    *services(NORDIC_UART_SERVICE_UUID, bed_types={BED_TYPE_SHUDA, BED_TYPE_CALMA}, connectable=True),
    *services(
        OKIMAT_SERVICE_UUID,
        bed_types={
            BED_TYPE_OKIN_UUID, BED_TYPE_LEGGETT_OKIN, BED_TYPE_OKIN_7BYTE, BED_TYPE_RESIDENT,
            BED_TYPE_OKIN_REMOTE_BTS,
        },
    ),
    # Pairing-only receivers advertise just a name until bonded.
    names(
        *(
            f"{okin}*{receiver}"
            for okin in ("OKIN", "Okin", "okin")
            for receiver in ("Receiver", "receiver")
        ),
        bed_types={BED_TYPE_OKIN_UUID},
    ),
    # Nordic's company ID; detection requires an OKIN or SmartBed name with it.
    manufacturer(MANUFACTURER_ID_OKIN, bed_types={"smartbed"}),
    names("Headboard126", "Headboard265", bed_types={"smartbed"}),
)
