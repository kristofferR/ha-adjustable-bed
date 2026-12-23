"""The services the remote apps scan for; detection reads the company ID."""

from ..codec.cheerssleep import SERVICE
from ..profiles.relax_remote import ENWO, ENWO_SCAN_SERVICE, MODELS
from ._hints import services

HINTS = services(SERVICE, bed_types=set(MODELS)) + services(
    ENWO_SCAN_SERVICE, bed_types={ENWO.bed_type}
)
