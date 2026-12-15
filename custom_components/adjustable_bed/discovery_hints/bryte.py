"""Bryte Balance consumer models advertise 681e even when transport selection differs."""

from ..profiles.bryte import V4
from ._hints import ServiceHint

HINTS = (ServiceHint(uuid=V4.service, bed_types=frozenset({"bryte"})),)
