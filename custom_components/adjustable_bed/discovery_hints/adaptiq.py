"""Adaptiq Sleep scans by service alone."""

from ..profiles.adaptiq import ADVERTISED_SERVICE
from ._hints import services

HINTS = services(ADVERTISED_SERVICE, bed_types={"adaptiq"})
