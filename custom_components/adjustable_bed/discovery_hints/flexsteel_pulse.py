"""Resolved names used by the Flexsteel Pulse device picker."""

from ..const import BED_TYPE_FLEXSTEEL_PULSE
from ..profiles.flexsteel_pulse import MODELS
from ._hints import Case, NameHint

HINTS = (
    NameHint(
        patterns=tuple(model.prefix for model in MODELS.values() if not model.conditional),
        bed_types=frozenset({BED_TYPE_FLEXSTEEL_PULSE}),
        case=Case.IGNORE_CASE,
    ),
    NameHint(
        patterns=tuple(f"{model.prefix}*FLX" for model in MODELS.values() if model.conditional),
        bed_types=frozenset({BED_TYPE_FLEXSTEEL_PULSE}),
        case=Case.IGNORE_CASE,
        manifest=False,
    ),
)
