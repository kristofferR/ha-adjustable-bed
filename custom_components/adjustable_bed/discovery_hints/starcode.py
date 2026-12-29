"""StarCode discovery hints: Star bases, ELEVATE lifts and SleepStar."""

from ..const import (
    BED_TYPE_EASY_REST,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SLEEPSTAR,
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_STAR_ELEVATE,
    BED_TYPE_STARCODE_ABM5_4,
    BED_TYPE_STARCODE_M1X12,
    BED_TYPE_STARCODE_M5X5,
)
from ..profiles.easy_rest import ELEVATE_PREFIX, STAR_PREFIX
from ..profiles.sleep_spa import RECEIVER_PREFIXES
from ._hints import Case, Hint, names

# The apps match a "star" prefix in any case; bases advertise these spellings.
SCAN = names(
    "STAR", "Star", "star", bed_types={BED_TYPE_STARCODE_ABM5_4, BED_TYPE_SLEEPYS_BOX25, "sealy_posturematic"}
)

HINTS: tuple[Hint, ...] = (
    SCAN,
    names(
        STAR_PREFIX, STAR_PREFIX.capitalize(),
        bed_types={BED_TYPE_EASY_REST, BED_TYPE_SLEEPYS_BOX25, BED_TYPE_STARCODE_M5X5, BED_TYPE_STARCODE_M1X12},
        case=Case.FOLD,
        connectable=True,
    ),
    names(ELEVATE_PREFIX, bed_types={BED_TYPE_EASY_REST, BED_TYPE_STAR_ELEVATE}, case=Case.FOLD),
    names("SLEEPSTAR", bed_types={BED_TYPE_SLEEPSTAR}, case=Case.FOLD),
    # The broad Star matcher already admits these advertisements.
    names(*RECEIVER_PREFIXES, bed_types={BED_TYPE_SLEEP_SPA}, case=Case.IGNORE_CASE, manifest=False),
)
