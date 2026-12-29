"""Resolved names used by the Flexsteel Pulse device picker."""

from ..const import BED_TYPE_FLEXSTEEL_PULSE
from ..profiles.flexsteel_pulse import MODELS, STAR_ALIASES
from ._hints import Case, NameHint

HINTS = (
    NameHint(
        patterns=tuple(model.prefix for model in MODELS.values() if not model.conditional),
        bed_types=frozenset({BED_TYPE_FLEXSTEEL_PULSE}),
        case=Case.IGNORE_CASE,
    ),
    NameHint(
        patterns=tuple(
            dict.fromkeys(
                f"{prefix}*FLX"
                for model in MODELS.values()
                if model.conditional
                for prefix in (model.prefix, *STAR_ALIASES.get(model.key, ()))
            )
        ),
        bed_types=frozenset({BED_TYPE_FLEXSTEEL_PULSE}),
        case=Case.IGNORE_CASE,
        manifest=False,
    ),
)
