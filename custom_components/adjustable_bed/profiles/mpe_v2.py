"""Model selectors from MPE Smart Bedding 5.8.0's stock BLE app."""

from typing import Final

# The app checks these case-sensitive substrings in factory order.
# The 201 branch consumes MpeV2B-3 before the 203 branch can see it.
MODEL_SELECTORS: Final = {
    "201": ("MpeV2B-1", "MpeV2L-1", "MpeV2B-3"),
    "203": ("MpeV2L-3",),
    "202": ("MpeV2L-2", "MpeV2B-2"),
    "209": ("MpeV2L-9", "MpeV2B-9"),
    "207": ("MpeV2L-7", "MpeV2B-7"),
}
MODEL_CHOICES: Final = {
    model: f"{model} ({', '.join(MODEL_SELECTORS[model])})"
    for model in sorted(MODEL_SELECTORS)
}

# The earlier adaptive and V3 branches can take precedence over V2.
_EARLIER_SELECTORS: Final = (
    "H122", "M62BS", "M61S", "MpeV3B-5", "MpeV3L-5",
    "MpeV3B-9", "MpeV3L-9", "MpeV3B-7", "MpeV3L-7",
)


def receiver_model(name: str | None) -> str | None:
    """Resolve a live platform name to one of the supported V2 models."""
    if not name or any(selector in name for selector in _EARLIER_SELECTORS):
        return None
    return next(
        (
            model
            for model, selectors in MODEL_SELECTORS.items()
            if any(selector in name for selector in selectors)
        ),
        None,
    )
