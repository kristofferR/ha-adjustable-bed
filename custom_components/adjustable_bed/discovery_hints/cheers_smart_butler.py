"""Shared advertisement hints for explicit CHEERS Smart Butler setup."""

from ..const import BED_TYPE_CHEERS_SMART_BUTLER
from ..profiles.cheers_smart_butler import MATTRESS_NAMES, MOTOR_SERVICE
from ._hints import Case, Hint, NameHint, ServiceHint

_TYPES = frozenset({BED_TYPE_CHEERS_SMART_BUTLER})
HINTS: tuple[Hint, ...] = (
    ServiceHint(uuid=MOTOR_SERVICE, bed_types=_TYPES),
    NameHint(patterns=MATTRESS_NAMES, bed_types=_TYPES, case=Case.IGNORE_CASE, connectable=True),
)
