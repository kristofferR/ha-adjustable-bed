"""Adaptiq Sleep scans by service alone."""

from ..profiles.adaptiq import ADVERTISED_SERVICE, ADVERTISED_SERVICE_V2
from ._hints import services

HINTS = services(ADVERTISED_SERVICE, ADVERTISED_SERVICE_V2, bed_types={"adaptiq"})
