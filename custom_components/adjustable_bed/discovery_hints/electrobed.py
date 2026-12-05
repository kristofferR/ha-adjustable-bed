"""ELECTROBED shares its advertised names with other FF-frame apps."""

from ..const import BED_TYPE_ELECTROBED
from ..profiles.ff_frame import ELECTROBED_SCAN_NAMES
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(*ELECTROBED_SCAN_NAMES, bed_types=(BED_TYPE_ELECTROBED,), anywhere=True, manifest=False),
)
