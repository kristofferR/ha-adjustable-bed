"""Ortho-Well and OrthoWell Smart pumps, by the exact names their apps look for."""

from ..const import BED_TYPE_ORTHO_WELL, BED_TYPE_ORTHOWELL_SMART
from ..profiles.orthowell import CHANNEL_PREFIX, FACTORY_PREFIX, LETTER_PREFIX
from ._hints import NameHint

HINTS = (
    NameHint(
        patterns=(LETTER_PREFIX,),
        bed_types=frozenset({BED_TYPE_ORTHO_WELL, BED_TYPE_ORTHOWELL_SMART}),
    ),
    NameHint(
        patterns=(CHANNEL_PREFIX, FACTORY_PREFIX),
        bed_types=frozenset({BED_TYPE_ORTHOWELL_SMART}),
    ),
)
