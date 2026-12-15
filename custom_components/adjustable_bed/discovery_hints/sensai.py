"""Limit automatic discovery to catalog tokens, MM pads and the shared service."""

from ..const import BED_TYPE_SENSAI
from ..profiles.sensai import MODELS, SERVICE
from ._hints import Hint, names, services

HINTS: tuple[Hint, ...] = (
    names(*sorted(MODELS), "MM_", bed_types={BED_TYPE_SENSAI}),
    *services(SERVICE, bed_types={BED_TYPE_SENSAI}, connectable=True),
)
