"""Shared advertisement hints for explicit CHEERS Smart Butler setup."""

from ..const import BED_TYPE_CHEERS_SMART_BUTLER
from ..profiles.cheers_smart_butler import MATTRESS_NAME_PATTERNS, MOTOR_SERVICE
from ._hints import Case, Hint, ServiceHint, names

_TYPES = frozenset({BED_TYPE_CHEERS_SMART_BUTLER})
# An exact 012 is accepted in setup. A 012* advertisement is too broad.
HINTS: tuple[Hint, ...] = (
    ServiceHint(uuid=MOTOR_SERVICE, bed_types=_TYPES),
    names(*MATTRESS_NAME_PATTERNS, bed_types=_TYPES, case=Case.IGNORE_CASE, connectable=True),
)
