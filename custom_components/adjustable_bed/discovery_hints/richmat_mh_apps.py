"""Shared signals admit discovery; selecting an app remains explicit."""

from ..const import (
    BED_TYPE_DOCTOR_SLEEP,
    BED_TYPE_POSH_LAVISH,
    BED_TYPE_RICHMAT,
    RICHMAT_MH_APP_CATALOGS,
)
from ..profiles.doctor_sleep import SURFACES
from ..profiles.posh_lavish import NAME_PREFIXES as POSH_LAVISH_PREFIXES
from ..profiles.richmat_mh_apps import SURFACE_IDS
from ._hints import Case, Hint, names

# No advertised UUID is required by either app's first-four-character rule.
# Shared transport UUIDs cannot distinguish these apps from existing families.
# The apps compare the ID without regard to case; beds advertise it in upper
# case, so discovery admits only that spelling.
_OLDER_CATALOGS = set(RICHMAT_MH_APP_CATALOGS) - {BED_TYPE_DOCTOR_SLEEP}
HINTS: tuple[Hint, ...] = (
    # Admit advertised model codes in uppercase. Case-folding every prefix
    # would also wake HA for "firmware", "warmup" and "wormhole".
    names(
        *(key.upper() for key in SURFACES if len(key) == 4),
        bed_types={BED_TYPE_RICHMAT, BED_TYPE_DOCTOR_SLEEP},
    ),
    names(
        "qrrm", "Cool Touch",
        bed_types={BED_TYPE_RICHMAT, BED_TYPE_DOCTOR_SLEEP}, case=Case.IGNORE_CASE,
    ),
    names(
        *(model.upper() for model in SURFACE_IDS if len(model) == 4),
        bed_types={BED_TYPE_RICHMAT, *_OLDER_CATALOGS},
    ),
    names("HJ_Bed", bed_types={BED_TYPE_RICHMAT, *_OLDER_CATALOGS}, anywhere=True),
    names(*POSH_LAVISH_PREFIXES, bed_types={BED_TYPE_POSH_LAVISH}, case=Case.IGNORE_CASE),
)
