"""Shared service for setup. Only an owner can supply the exact hardware name."""

from ..codec.smart_mattress_pro import SERVICE
from ..const import BED_TYPE_SMART_MATTRESS_PRO
from ._hints import ServiceHint

HINTS = (ServiceHint(uuid=SERVICE, bed_types=frozenset({BED_TYPE_SMART_MATTRESS_PRO})),)
