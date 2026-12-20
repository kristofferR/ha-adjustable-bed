"""ZXA is a candidate name only. FFF0 is widely shared."""

from ..const import BED_TYPE_CNZXA
from ..profiles.cnzxa import PREFIX
from ._hints import names

HINTS = (
    names(PREFIX, anywhere=True, bed_types={BED_TYPE_CNZXA}),
    names(PREFIX, anywhere=True, bed_types={BED_TYPE_CNZXA}, packet_name_only=True, manifest=False),
)
