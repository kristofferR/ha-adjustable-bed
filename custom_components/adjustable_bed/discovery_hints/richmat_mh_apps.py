"""Shared signals admit discovery; selecting an app remains explicit."""

from ..const import (
    BED_TYPE_DOCTOR_SLEEP,
    BED_TYPE_FAFACASA,
    BED_TYPE_POSH_LAVISH,
    BED_TYPE_RICHMAT,
    BED_TYPE_RM_SMART_BED,
    BED_TYPE_RMBED,
    BED_TYPE_RUF_BETTEN,
    RICHMAT_MH_APP_CATALOGS,
)
from ..profiles.doctor_sleep import SURFACES
from ..profiles.posh_lavish import NAME_PREFIXES as POSH_LAVISH_PREFIXES
from ..profiles.richmat_mh_apps import SURFACE_IDS, models
from ..profiles.rmbed import SURFACES as RMBED_SURFACES
from ..profiles.ruf_motor2 import SCAN_NAME as RUF_SCAN_NAME
from ..profiles.ruf_motor2 import SCAN_PREFIXES as RUF_SCAN_PREFIXES
from ._hints import Case, Hint, NameHint, names


class _RufModelName(NameHint):
    """Recognize the model code as a token before the receiver's suffix."""

    def matches_name(self, name: str) -> bool:
        return not name[4:5].isalpha() and super().matches_name(name)


# No advertised UUID is required by either app's first-four-character rule.
# Shared transport UUIDs cannot distinguish these apps from existing families.
# The apps compare the ID without regard to case; beds advertise it in upper
# case, so discovery admits only that spelling.
_RMBED_BUILDS = {BED_TYPE_RMBED, BED_TYPE_RM_SMART_BED}
_OLDER_CATALOGS = (
    set(RICHMAT_MH_APP_CATALOGS) - {BED_TYPE_DOCTOR_SLEEP, BED_TYPE_FAFACASA} - _RMBED_BUILDS
)
HINTS: tuple[Hint, ...] = (
    # Admit advertised model codes in uppercase. Case-folding every prefix
    # would also wake HA for "firmware", "warmup" and "wormhole".
    names(
        *(key.upper() for key in SURFACES if len(key) == 4),
        bed_types={BED_TYPE_RICHMAT, BED_TYPE_DOCTOR_SLEEP},
    ),
    names(
        *(key.upper() for key in RMBED_SURFACES if len(key) == 4),
        bed_types={BED_TYPE_RICHMAT, *_RMBED_BUILDS},
    ),
    names(
        *(key.upper() for key in models(RICHMAT_MH_APP_CATALOGS[BED_TYPE_FAFACASA])),
        bed_types={BED_TYPE_RICHMAT, BED_TYPE_FAFACASA},
    ),
    names("qrrm", bed_types={BED_TYPE_RICHMAT, BED_TYPE_FAFACASA}, case=Case.IGNORE_CASE),
    names(
        "qrrm", "Cool Touch",
        bed_types={BED_TYPE_RICHMAT, BED_TYPE_DOCTOR_SLEEP, *_RMBED_BUILDS}, case=Case.IGNORE_CASE,
    ),
    names(
        *(model.upper() for model in SURFACE_IDS if len(model) == 4),
        bed_types={BED_TYPE_RICHMAT, *_OLDER_CATALOGS},
    ),
    names("HJ_Bed", bed_types={BED_TYPE_RICHMAT, *_OLDER_CATALOGS}, anywhere=True),
    names(*POSH_LAVISH_PREFIXES, bed_types={BED_TYPE_POSH_LAVISH}, case=Case.IGNORE_CASE),
    # Existing Richmat matchers admit the uppercase codes. Read the device name
    # case-insensitively to offer the app after discovery.
    _RufModelName(
        patterns=RUF_SCAN_PREFIXES, bed_types=frozenset({BED_TYPE_RUF_BETTEN}),
        case=Case.IGNORE_CASE, manifest=False, device_name_only=True,
    ),
    names(
        RUF_SCAN_NAME, bed_types={BED_TYPE_RUF_BETTEN},
        case=Case.IGNORE_CASE, device_name_only=True,
    ),
)
