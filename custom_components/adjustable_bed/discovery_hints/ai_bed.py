"""AI Bed app candidates; explicit selection is required on shared names."""

from ..profiles.ai_bed import ADAPTIVE_MODELS, V2_SELECTORS
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(
        *ADAPTIVE_MODELS.values(),
        "limos",
        "QRRM",
        "MPE_HJ001",
        "MPE_HJ010",
        "MPE_HJ011",
        "MpeV3B-5",
        "MpeV3L-5",
        "MpeV3B-7",
        "MpeV3L-7",
        "MpeV3B-9",
        "MpeV3L-9",
        *(selector for selectors in V2_SELECTORS.values() for selector in selectors),
        bed_types={"ai_bed"},
        anywhere=True,
    ),
)
