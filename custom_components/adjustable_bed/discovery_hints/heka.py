"""HEKA receiver names. The service alone is shared with other apps."""

from ..const import BED_TYPE_HEKA
from ..profiles.heka import BASES, BOUND_ONLY, PRIMARY
from ._hints import Case, NameHint

HINTS = (
    NameHint(
        patterns=tuple(f"{key.upper()}-" for key in BASES), bed_types=frozenset({BED_TYPE_HEKA})
    ),
    NameHint(
        patterns=tuple(f"{key.upper()}-" for key in (*PRIMARY, *BOUND_ONLY)),
        case=Case.IGNORE_CASE,
        bed_types=frozenset({BED_TYPE_HEKA}),
    ),
)
