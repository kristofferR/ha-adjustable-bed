"""Ergo Wellness's scan name is also used by the Dawn House app."""

from ..profiles.ergo_wellness import SCAN_NAME
from ._hints import names

HINTS = (names(SCAN_NAME, bed_types={"ergo_wellness"}, anywhere=True, connectable=True),)
