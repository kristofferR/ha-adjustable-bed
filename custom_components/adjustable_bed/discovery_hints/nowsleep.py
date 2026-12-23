"""Names the Nowsleep family of remotes lists. Other Richmat and OKIN apps list them too."""

from ..const import BED_TYPE_NOWSLEEP, BED_TYPE_WHALE_SLEEP
from ..profiles.nowsleep import BROAD_NAME, OKIN_NAMES, RICHMAT_NAMES
from ._hints import SMARTBED, names

HINTS = (
    names(*RICHMAT_NAMES, bed_types={BED_TYPE_NOWSLEEP}),
    names(
        *(name for name in OKIN_NAMES if name not in (BROAD_NAME, "SMARTBED")),
        bed_types={BED_TYPE_NOWSLEEP, BED_TYPE_WHALE_SLEEP},
    ),
    names(*SMARTBED, bed_types={BED_TYPE_NOWSLEEP, BED_TYPE_WHALE_SLEEP}, connectable=True),
)
