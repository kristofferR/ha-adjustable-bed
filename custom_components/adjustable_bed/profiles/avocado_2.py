"""Avocado 2.0.0. The picker, not the advertisement, selects the remote."""

from typing import Final

from ..execution import STREAM_HOLD
from .avocado_plus import MEMORY, PRESETS
from .richmat import Button, RichmatProfile

SCAN_TERMS: Final = (
    "QRRM",
    "COOL",
    "MPE_",
    "209A05",
    "208A14",
    "200U",
    "FC200",
    "200I",
    "400I",
    "800I",
    "L&P-",
    "L&P ",
    "Luffabenz",
)
PRODUCTS: Final = {
    "UTRM": "Eco V2 (UTRM)",
    "URRM": "Eco Plus V2 (URRM)",
    "P4RN": "Avocado Plus Adjustable Base (P4RN)",
}
MOTORS: Final = {"UTRM": 2, "URRM": 4, "P4RN": 3}
PROBE_INTERVAL: Final = 0.05
PROBES: Final = (
    ("CheckClock", 1),
    ("CheckLight", 1),
    ("CheckAroma", 0),
    ("CheckMattress", 1),
    ("CheckLumbarMattress", 1),
    ("CheckSnore", 0),
    ("CheckSpeech", 0),
    ("CheckDetection", 0),
    ("QueryVersion", 0),
)
VERSION_ONE: Final = (
    ("BedCurrentMode", 0),
    ("Motor1CurrentAngle", 1),
    ("Motor2CurrentAngle", 2),
    ("Motor3CurrentAngle", 3),
    ("Motor4CurrentAngle", 4),
    ("CurrentMassageMode", 0),
    ("CurrentBedLightStatus", 0),
)


def _product(model: str, axes: dict[Button, int], *presets: Button) -> RichmatProfile:
    return RichmatProfile(
        key=f"avocado_2:{model}",
        transports=("n1", "w1", "w2", "w3", "w4", "w5"),
        execution=STREAM_HOLD,
        motor_repeat_ms=100,
        stop=0x6E,
        memory=MEMORY[:1] if model == "URRM" else MEMORY,
        epoch_first_hex=True,
        codes={
            "head_up": 0x24,
            "head_down": 0x25,
            "feet_up": 0x26,
            "feet_down": 0x27,
            "flat": 0x31,
            "light_toggle": 0x3C,
            "massage_head_up": 0x4C,
            "massage_foot_up": 0x4E,
            "massage_mode": 0x48,
            # Eco V2 assigns Off and 10 minutes the same key.
            "massage_off": 0x5F if model == "UTRM" else 0x5E,
            **axes,
            **{name: PRESETS[name][0] for name in presets},
        },
    )


PROFILES: Final = {
    "UTRM": _product(
        "UTRM", {"head_feet_up": 0x29, "head_feet_down": 0x2A}, "anti_snore", "zero_g"
    ),
    "URRM": _product(
        "URRM",
        {"pillow_up": 0x3F, "pillow_down": 0x40, "lumbar_up": 0x41, "lumbar_down": 0x42},
        "anti_snore",
    ),
    "P4RN": _product(
        "P4RN",
        {"lumbar_up": 0x3F, "lumbar_down": 0x40, "sleep_aid": 0x86},
        "anti_snore",
        "zero_g",
        "tv",
        "lounge",
    ),
}
