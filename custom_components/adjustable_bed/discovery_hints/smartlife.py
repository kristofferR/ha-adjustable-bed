"""Hints only. Most registrations have no universal name prefix."""

from ..const import BED_TYPE_SMARTLIFE
from ..profiles.smartlife import COW_PREFIX, SERVICE
from ._hints import Case, Hint, ServiceHint, names

HINTS: tuple[Hint, ...] = (
    ServiceHint(uuid=SERVICE, bed_types=frozenset({BED_TYPE_SMARTLIFE})),
    names(COW_PREFIX, case=Case.IGNORE_CASE, bed_types={BED_TYPE_SMARTLIFE}),
)
