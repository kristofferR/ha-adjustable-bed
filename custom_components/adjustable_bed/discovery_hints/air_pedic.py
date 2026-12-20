"""Air-Pedic shares receiver names with other mattress and base apps."""

from ..const import BED_TYPE_AIR_PEDIC
from ..profiles.air_pedic import PREFIXES
from ._hints import Case, names

HINTS = (names(*PREFIXES, bed_types={BED_TYPE_AIR_PEDIC}, case=Case.IGNORE_CASE),)
