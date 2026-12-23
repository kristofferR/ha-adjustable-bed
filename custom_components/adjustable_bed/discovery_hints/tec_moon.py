"""The apps match the name only. The unit also advertises its control service."""

from ..codec.tec_moon import SERVICE
from ._hints import names, services

HINTS = (
    *services(SERVICE, bed_types={"tec_moon"}),
    names("MC-", bed_types={"tec_moon"}),
)
