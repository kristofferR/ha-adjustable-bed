"""Names shared with other Richmat apps that can map to a Sven & Son layout."""

from ..const import BED_TYPE_RICHMAT_CLASSIC_APPS
from ..profiles.svenson import SCAN_PREFIXES
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (names(*SCAN_PREFIXES, bed_types={BED_TYPE_RICHMAT_CLASSIC_APPS}),)
