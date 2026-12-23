"""Bryte Balance consumer models advertise 681e even when transport selection differs.

First-generation mattresses share Jensen's 1234 service, so only their service
data record tells them apart.
"""

from ..const import BED_TYPE_BRYTE_SLEEP
from ..profiles.bryte import V4
from ..profiles.bryte_sleep import SERVICE
from ._hints import Hint, ServiceDataHint, ServiceHint

HINTS: tuple[Hint, ...] = (
    ServiceHint(uuid=V4.service, bed_types=frozenset({"bryte"})),
    ServiceDataHint(uuid=SERVICE, bed_types=frozenset({BED_TYPE_BRYTE_SLEEP})),
)
