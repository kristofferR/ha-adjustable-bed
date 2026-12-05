"""Direct bed routes from MPE Smart Bedding 5.8.0."""

from dataclasses import replace
from typing import Final

from .ai_bed import AA_MOTION, FFE0, FFE1, PRIMARY_ACTIONS, PROFILES, Action, Profile

# The app checks these case-sensitive substrings in factory order.
# The 201 branch consumes MpeV2B-3 before the 203 branch can see it.
MODEL_SELECTORS: Final = {
    "305": ("MpeV3B-5", "MpeV3L-5"),
    "309": ("MpeV3B-9", "MpeV3L-9"),
    "307": ("MpeV3B-7", "MpeV3L-7"),
    "201": ("MpeV2B-1", "MpeV2L-1", "MpeV2B-3"),
    "203": ("MpeV2L-3",),
    "202": ("MpeV2L-2", "MpeV2B-2"),
    "209": ("MpeV2L-9", "MpeV2B-9"),
    "207": ("MpeV2L-7", "MpeV2B-7"),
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
    "qrrm": "QRRM (Sleep only)",
}

# These unsupported routes win over later matches in the stock factory.
_ADAPTIVE_SELECTORS: Final = ("H122", "M62BS", "M61S")
_NON_BED_SELECTORS: Final = ("MPE_HJ008", "MpeV2C-5", "MpeV3C-5", "M800", "WT")
_SHARED_BED_PRESETS: Final = {
    key: PRIMARY_ACTIONS[key]
    for key in (
        "sleep_recall", "leisure_recall", "leisure_program", "deep_recall", "deep_program",
        "relax_recall", "relax_program", "sleep_aid_recall", "sleep_aid_program",
    )
}
_V2_L201: Final = Profile(
    "mpe_v2_201", "ai_bed", 300, AA_MOTION, FFE0, FFE1, FFE1, release_count=2, heartbeat=True
)
_V2_202: Final = Profile(
    "mpe_v2_202", "ai_bed", 500,
    AA_MOTION | _SHARED_BED_PRESETS | {
        "decomp_recall": Action("Decompression recall", 0x14, (17, 0)),
        "decomp_program": Action("Decompression program", 0x14, (16, 0), save=True),
    },
    FFE0, FFE1, FFE1, release_count=2, heartbeat=True,
)
_V3: Final = Profile(
    "mpe_v3", "ai_bed", 500,
    AA_MOTION | _SHARED_BED_PRESETS | {"wake_up_recall": PRIMARY_ACTIONS["wake_up_recall"]},
    FFE0, FFE1, FFE1, release_count=2, heartbeat=True,
)
MODEL_PROFILES: Final = {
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
    "qrrm": replace(PROFILES["qrrm"], key="mpe_qrrm"),
}

# These models use the capability-aware shared bed controls.
COMFORT_MODELS: Final = ("202", "207", "209", "305", "307", "309")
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
    if not name or any(selector in name for selector in _ADAPTIVE_SELECTORS):
        return None
    for model, selectors in MODEL_SELECTORS.items():
        if model == "limos" and any(selector in name for selector in _NON_BED_SELECTORS):
            return None
        if any(selector in name for selector in selectors):
            return model
    return None
