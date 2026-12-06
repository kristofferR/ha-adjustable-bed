"""Langjue catalog discovery on the shared Smartbed prefix."""

from ..const import BED_TYPE_LANGJUE
from ..profiles.langjue import SMARTBED_NAME_PREFIX
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(SMARTBED_NAME_PREFIX, bed_types={BED_TYPE_LANGJUE}, connectable=True),
)
