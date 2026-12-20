"""Only the advertised local name suggests +XP BASE."""

from ..const import BED_TYPE_XPBASE
from ..profiles.xpbase import SCAN_WORDS
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(*SCAN_WORDS, bed_types={BED_TYPE_XPBASE}, anywhere=True, packet_name_only=True),
)
