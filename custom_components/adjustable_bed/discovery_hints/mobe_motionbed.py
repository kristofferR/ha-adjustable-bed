"""Shared advertisements accepted by the MOBE motion bed app."""

from ..const import BED_TYPE_MOBE_MOTIONBED
from ..profiles.mobe_motionbed import NAME_PREFIX, SERVICE
from ._hints import Hint, NameHint, ServiceHint

_TYPES = frozenset({BED_TYPE_MOBE_MOTIONBED})
HINTS: tuple[Hint, ...] = (
    NameHint(patterns=(NAME_PREFIX,), bed_types=_TYPES, connectable=True),
    ServiceHint(uuid=SERVICE, bed_types=_TYPES, connectable=True),
)
