"""Direct bed routes from MPE Smart Bedding 5.8.0."""

from dataclasses import replace
from typing import Final

from .ai_bed import (
    AA_MOTION,
    BED_PRESETS,
    FFE0,
    FFE1,
    PRIMARY_ACTIONS,
    PROFILES,
    V2_ACTIONS,
    V2_SELECTORS,
    Profile,
)

ADAPTIVE_MODELS: Final = {"h122": "H122", "m62bs": "M62BS", "m61s": "M61S"}
ADAPTIVE_SERVICE: Final = "8653000a-43e6-47b7-9cb0-5fc21d4ae340"
ADAPTIVE_WRITE: Final = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
ADAPTIVE_NOTIFY: Final = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
# Presentation order and corresponding p1–p6 indexes. The right side adds six.
ADAPTIVE_ZONES: Final = {"shoulder": 0, "back": 1, "waist": 3, "lumbar": 4, "hip": 5, "leg": 2}

# The app checks these case-sensitive substrings in factory order.
# The 201 branch consumes MpeV2B-3 before the 203 branch can see it.
MODEL_SELECTORS: Final = {
    **{model: (selector,) for model, selector in ADAPTIVE_MODELS.items()},
    "305": ("MpeV3B-5", "MpeV3L-5"),
    "309": ("MpeV3B-9", "MpeV3L-9"),
    "307": ("MpeV3B-7", "MpeV3L-7"),
    **V2_SELECTORS,
    "limos": ("limos",),
    "hj001": ("MPE_HJ001", "MPE_HJ010", "MPE_HJ011"),
    "qrrm": ("QRRM",),
}
MODEL_CHOICES: Final = {
    model: f"{model} ({', '.join(MODEL_SELECTORS[model])})"
    for model in sorted(MODEL_SELECTORS) if model.isdecimal()
} | {
    "limos": "Limos (MPE Smart Bedding only)",
    "hj001": "HJ001, HJ010 and HJ011",
    "qrrm": "QRRM",
} | ADAPTIVE_MODELS

# These unsupported routes win over later matches in the stock factory.
_NON_BED_SELECTORS: Final = ("MPE_HJ008", "MpeV2C-5", "MpeV3C-5", "M800", "WT")
_V2_L201: Final = Profile(
    "mpe_v2_201", "ai_bed", 300, V2_ACTIONS,
    FFE0, FFE1, FFE1, release_count=2, heartbeat=True,
)
_V2_202: Final = Profile(
    "mpe_v2_202", "ai_bed", 500, V2_ACTIONS,
    FFE0, FFE1, FFE1, release_count=2, heartbeat=True,
)
_V3: Final = Profile(
    "mpe_v3", "ai_bed", 500,
    AA_MOTION | BED_PRESETS | {"wake_up_recall": PRIMARY_ACTIONS["wake_up_recall"]},
    FFE0, FFE1, FFE1, release_count=2, heartbeat=True,
)
MODEL_PROFILES: Final = {
    **{
        model: Profile(f"mpe_{model}", "ai_bed", 0, {}, ADAPTIVE_SERVICE, ADAPTIVE_WRITE,
                       ADAPTIVE_NOTIFY)
        for model in ADAPTIVE_MODELS
    },
    "201": _V2_L201,
    "202": _V2_202,
    "203": _V2_L201,
    "207": _V2_202,
    "209": _V2_202,
    "305": _V3,
    "307": _V3,
    "309": _V3,
    "limos": replace(PROFILES["limos"], key="mpe_limos", codec="limoss-plaintext-sum"),
    "hj001": replace(PROFILES["hj001"], key="mpe_hj001"),
    # MPE builds the HJ001 screen for QRRM (A89 P2), unlike AI Bed's Sleep-only route.
    "qrrm": replace(PROFILES["hj001"], key="mpe_qrrm"),
}

# These models use the capability-aware shared bed controls.
COMFORT_MODELS: Final = ("202", "207", "209", "305", "307", "309")
SETTINGS_MODELS: Final = ("201", "203", *COMFORT_MODELS, "hj001")
# The music screen: the bed keeps the tracks, the app bundles their names (12, 10
# or six of them, chosen by the count the bed reports).
MUSIC_ROWS: Final = {12: 12, 10: 10}
MUSIC_OTHER_ROWS: Final = 6
MUSIC_VOLUME_MAX: Final = 31
# Only these names show the music screen's smart switch.
MUSIC_SMART_NAMES: Final = ("M1", "M2", "M3")
COMFORT_COMMANDS: Final = {
    "lamp_on": (0x1C, (1,)),
    "lamp_off": (0x1C, (0,)),
    "massage_head_on": (0x16, (1, 0)),
    "massage_head_off": (0x16, (2, 0)),
    "massage_foot_on": (0x16, (0, 1)),
    "massage_foot_off": (0x16, (0, 2)),
    **{f"massage_mode_{i + 1}": (0x18, (i,)) for i in range(3)},
    **{f"massage_timer_{i * 10}": (0x1A, (i,)) for i in range(1, 4)},
}


def receiver_model(name: str | None) -> str | None:
    """Resolve a live platform name using the stock factory's route precedence."""
    if not name:
        return None
    for model, selectors in MODEL_SELECTORS.items():
        if model == "limos" and any(selector in name for selector in _NON_BED_SELECTORS):
            return None
        if any(selector in name for selector in selectors):
            return model
    return None
