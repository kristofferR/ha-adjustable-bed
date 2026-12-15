"""Registered GM Bed Control 3.0.2 remote names shared with other apps."""

from ..const import BED_TYPE_GMMOTORS_302
from ..profiles.gmmotors_302 import PREFIXES
from ._hints import Case, names

# Keep the manifest to whole upper/lower spellings. The app's lookup also
# accepts mixed case on receivers admitted by other signals or selected by hand.
HINTS = (
    names(*PREFIXES, case=Case.FOLD, bed_types={BED_TYPE_GMMOTORS_302}),
    names(*PREFIXES, case=Case.IGNORE_CASE, manifest=False, bed_types={BED_TYPE_GMMOTORS_302}),
)
