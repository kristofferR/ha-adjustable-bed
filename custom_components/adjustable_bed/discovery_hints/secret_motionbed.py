"""Shared advertisements accepted by the Secret Motion Bed app."""

from ..const import BED_TYPE_SECRET_MOTIONBED
from ..profiles.secret_motionbed import NAME_PREFIX, SERVICE
from ._hints import Hint, NameHint, ServiceHint

_TYPES = frozenset({BED_TYPE_SECRET_MOTIONBED})
HINTS: tuple[Hint, ...] = (
    NameHint(patterns=(NAME_PREFIX,), bed_types=_TYPES, connectable=True),
    ServiceHint(uuid=SERVICE, bed_types=_TYPES, connectable=True),
)
