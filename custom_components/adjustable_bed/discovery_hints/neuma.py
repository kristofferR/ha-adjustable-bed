"""Neuma uses the advertised service before checking the platform name."""

from ..codec.neuma import SERVICE
from ._hints import services

HINTS = services(SERVICE, bed_types={"neuma"})
