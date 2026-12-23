"""The service all three remote apps scan for; detection reads the company ID."""

from ..codec.cheerssleep import SERVICE
from ..profiles.relax_remote import MODELS
from ._hints import services

HINTS = services(SERVICE, bed_types=set(MODELS))
