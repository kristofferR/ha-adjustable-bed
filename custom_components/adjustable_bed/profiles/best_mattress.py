"""The Best Mattress Power Base 2.0.1 picker and its verified receiver menus."""

from dataclasses import dataclass
from typing import Final, Literal

from ..codec.richmat import TRANSPORTS
from ..execution import STREAM_HOLD

type Axis = Literal["back", "legs", "head_feet", "pillow", "lumbar"]

TRANSPORT_BY_UUID: Final = {
    transport.service_uuid: transport
    for transport in (TRANSPORTS[key] for key in ("n1", "w1", "w2", "w3", "w4", "w5"))
}
EXECUTION: Final = STREAM_HOLD
WRITE_MS: Final = 100
MOTOR_KEYS: Final[dict[Axis, tuple[int, int]]] = {
    "back": (0x24, 0x25),
    "legs": (0x26, 0x27),
    "head_feet": (0x29, 0x2A),
    "pillow": (0x3F, 0x40),
    "lumbar": (0x3F, 0x40),
}
POSITION_AXES: Final[tuple[Axis, ...]] = ("back", "legs", "pillow", "lumbar")
PRESETS: Final = {
    "zero_g": (0x45, 0x66),
    "anti_snore": (0x46, 0x69),
    "tv": (0x58, 0x64),
    "lounge": (0x59, 0x65),
    "memory_1": (0x2E, 0x2B),
    "memory_2": (0x2F, 0x2C),
}
TIMERS: Final = {10: 0x5F, 20: 0x63, 30: 0x61}

# The queue paces actual writes separately from the app's 50 ms producer.
PROBES: Final = (
    ("deviceFunctionItemCheckClock", 0),
    ("deviceFunctionItemCheckLight", 0),
    ("deviceFunctionItemCheckAroma", 0),
    ("deviceFunctionItemCheckMattress", 0),
    ("", 1),  # Lumbar mattress uses the ordinary key builder.
    ("deviceFunctionItemCheckSnore", 0),
    ("deviceFunctionItemCheckSpeech", 0),
    ("deviceFunctionItemCheckDetection", 0),
    ("deviceFunctionItemQueryVersion", 0),
)
VERSION_ONE_PROBES: Final = (
    ("deviceFunctionVersionOneBedCurrentMode", 0),
    *((f"deviceFunctionVersionOneMotor{axis}CurrentAngle", axis) for axis in range(1, 5)),
    ("deviceFunctionVersionOneCurrentMassageMode", 0),
    ("deviceFunctionVersionOneCurrentBedLightStatus", 0),
)
EXIT_LIMIT: Final = "deviceFunctionItemExitLimit"


@dataclass(frozen=True)
class Model:
    label: str
    extra_axes: tuple[Axis, ...]
    presets: tuple[str, ...]
    alarm_actions: tuple[str, ...] = ()
    light: bool = False
    massage: bool = False
    massage_off: int | None = None
    speaker: bool = False
    distinct_lumbar: bool = False


_MODELS: Final = {
    "BFRM": Model("BM2000 (BFRM)", ("head_feet",), ("zero_g", "anti_snore", "tv", "lounge")),
    "UTRM": Model(
        "BM3000 (UTRM)",
        ("head_feet",),
        ("anti_snore", "zero_g", "memory_1", "memory_2"),
        light=True,
        massage=True,
        massage_off=0x5F,
    ),
    "VSRM": Model(
        "BM4000 (VSRM)",
        ("pillow",),
        ("zero_g", "anti_snore", "tv", "memory_1"),
        ("zero_g", "anti_snore", "tv", "memory_1"),
        light=True,
        massage=True,
        massage_off=0x5E,
    ),
    "V0RM": Model(
        "BM5000 (V0RM)",
        ("lumbar", "pillow"),
        ("zero_g", "lounge", "tv"),
        light=True,
        massage=True,
        distinct_lumbar=True,
    ),
    "MQRN": Model(
        "BM400 (MQRN)",
        ("lumbar",),
        ("anti_snore", "zero_g", "tv", "lounge", "memory_1"),
        ("tv", "zero_g", "anti_snore", "lounge", "memory_1"),
        light=True,
        massage=True,
        massage_off=0x5E,
    ),
    "MTRN": Model(
        "BM500 (MTRN)",
        ("lumbar",),
        ("anti_snore", "zero_g", "tv", "memory_1"),
        ("anti_snore", "zero_g", "tv", "memory_1"),
        light=True,
        massage=True,
        massage_off=0x5E,
        speaker=True,
    ),
}
PICKER: Final = {code: model.label for code, model in _MODELS.items()}
MODELS: Final = {
    **_MODELS,
    # Its current saved record resolves with no applied bed configuration.
    "VORM": Model("BM5000 saved receiver (VORM)", ("lumbar", "pillow"), (), distinct_lumbar=True),
}
VARIANTS: Final = {code: model.label for code, model in MODELS.items()}

# A case-sensitive substring qualifies the app's scan, but cannot choose a model.
SCAN_KEYWORDS: Final = (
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
    *PICKER,
)
