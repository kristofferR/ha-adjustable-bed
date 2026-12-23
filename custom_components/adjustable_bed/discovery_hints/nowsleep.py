"""Names the Nowsleep family of remotes lists. Other Richmat and OKIN apps list them too."""

from ..const import BED_TYPE_NOWSLEEP, BED_TYPE_WHALE_SLEEP
from ..profiles.nowsleep import OKIN_NAMES, RICHMAT_NAMES
from ._hints import SMARTBED, names

# The apps also list any name starting with NORA, but people name phones that.
_TOO_BROAD = {"NORA", "SMARTBED"}

HINTS = (
    names(*RICHMAT_NAMES, bed_types={BED_TYPE_NOWSLEEP}),
    names(
        *(name for name in OKIN_NAMES if name not in _TOO_BROAD),
        bed_types={BED_TYPE_NOWSLEEP, BED_TYPE_WHALE_SLEEP},
    ),
    names(*SMARTBED, bed_types={BED_TYPE_NOWSLEEP, BED_TYPE_WHALE_SLEEP}, connectable=True),
)
