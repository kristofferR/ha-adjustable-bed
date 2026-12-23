"""Ativitá family discovery hints.

The apps list every named device and never read its services. Countless other
devices share FFE0, so it starts no discovery of its own and names no app.
Reconfigure offers the family for a bed with this service, and the user picks.
"""

from ..codec.ativita import SERVICE
from ..const import ATIVITA_BED_TYPES
from ._hints import Hint, services

HINTS: tuple[Hint, ...] = (*services(SERVICE, bed_types=ATIVITA_BED_TYPES),)
