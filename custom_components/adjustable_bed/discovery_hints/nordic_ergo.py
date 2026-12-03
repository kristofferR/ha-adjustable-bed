"""The shared scan words suggest the app; the product is always selected."""

from ..const import BED_TYPE_NORDIC_ERGO
from ..profiles.nordic_ergo import SCAN_WORDS
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(*SCAN_WORDS, bed_types={BED_TYPE_NORDIC_ERGO}, anywhere=True, packet_name_only=True),
)
