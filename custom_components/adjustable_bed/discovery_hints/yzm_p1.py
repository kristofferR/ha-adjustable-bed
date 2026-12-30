"""The P1 service opens an app choice only when the receiver name agrees."""

from ..codec.yzm_p1 import SERVICE
from ..const import BED_TYPE_CISLEEP, BED_TYPE_MINDCLOUD
from ._hints import ServiceHint

HINTS = (ServiceHint(uuid=SERVICE, bed_types=frozenset({BED_TYPE_MINDCLOUD, BED_TYPE_CISLEEP})),)
