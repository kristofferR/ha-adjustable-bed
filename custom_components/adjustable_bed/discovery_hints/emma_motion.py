"""The Emma app finds the mattress by its service. It has no name rule."""

from ..codec.emma_motion import SERVICE
from ._hints import services

HINTS = services(SERVICE, bed_types={"emma_motion"})
