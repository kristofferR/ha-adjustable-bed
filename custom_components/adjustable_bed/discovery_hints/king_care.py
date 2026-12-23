"""King Care receivers by the app's name prefixes, which it reads in any case.

KingKoil Smartlife's COW matchers already start discovery for the COWAY names.
The product code under company id 0xFFFF is too widely shared for a matcher.
"""

from ..const import BED_TYPE_KING_CARE
from ..profiles.king_care import NAMES
from ._hints import Case, names

_KING = tuple(name for name in NAMES if name.startswith("King-"))

HINTS = (
    names(*_KING, case=Case.FOLD, bed_types={BED_TYPE_KING_CARE}),
    names(*NAMES, case=Case.IGNORE_CASE, bed_types={BED_TYPE_KING_CARE}, manifest=False),
)
