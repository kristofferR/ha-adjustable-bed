"""Local P1 selections for Comfort Smart Bed, Alya Smart Bed and Rest Assist."""

from dataclasses import dataclass
from typing import Final, Literal

from ..codec.langjue import Op, WireFormat
from ..const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE, CONF_MOTOR_COUNT
from ..execution import STREAM_HOLD, ExecutionCapabilities

SERVICE: Final = "5a020001-c591-e131-0eb8-a30e24fe1275"
ALYA_VARIANT: Final = "alya_smart_bed"
ALYA_LABEL: Final = "Alya Smart Bed app (Affairs)"
REST_ASSIST_VARIANT: Final = "rest_assist"
REST_ASSIST_LABEL: Final = "Rest Assist app (Rondure Rotobed)"
REST_ASSIST_NAME_PREFIX: Final = "Smartbed"
NORDIC_MANUFACTURER_ID: Final = 89
PRESETS_ONLY: Final = "presets_only"
HEAD_FOOT: Final = "head_foot"
HANDSHAKE_DELAY_MS: Final = 1000
MOTOR_REFRESH_MS: Final = 500
QUICK_TAP_COOLDOWN_MS: Final = 500
PRESETS: Final = {
    "flat": 0x80,
    "relax_to_sleep": 0x20,
    "zero_g": 0x01,
    "reading": 0x02,
    "anti_snore": 0x04,
    "stretch": 0x08,
    "backrest": 0x09,
}
EXTRA_PRESETS: Final = {
    "relax_to_sleep": "Relax to Sleep",
    "stretch": "Stretch",
    "backrest": "Backrest",
}
MEMORY_MODES: Final = (0x05, 0x06, 0x07)


MASSAGE_ZONES: Final = {"head": 1, "foot": 2}
MASSAGE_PATTERNS: Final = (1, 2, 3, 4)
MASSAGE_TIMERS: Final = {10: 1, 20: 2, 30: 3}
MassageSetting = Literal["head", "foot", "timer", "pattern"]
MASSAGE_START: Final[tuple[tuple[int, MassageSetting, int], ...]] = (
    (0, "head", 1),
    (50, "timer", 10),
    (100, "pattern", 1),
    (150, "foot", 1),
)
MASSAGE_STOP: Final[tuple[tuple[int, MassageSetting, int], ...]] = ((0, "head", 0), (50, "foot", 0))


@dataclass(frozen=True, slots=True)
class Profile:
    wire: WireFormat
    memory_modes: tuple[int, ...]
    massage_start: tuple[tuple[int, MassageSetting, int], ...]
    massage_queries: tuple[tuple[int, Op, bytes], ...]
    name_code_start: int = 4
    execution: ExecutionCapabilities = STREAM_HOLD


COMFORT: Final = Profile(
    WireFormat.COMFORT, MEMORY_MODES, MASSAGE_START,
    (
        (0, Op.READ_MASSAGE_TIME, b""),
        (0, Op.READ_MASSAGE_STATE, b""),
        (0, Op.READ_MASSAGE_LEVEL, b"\x01"),
        (0, Op.READ_MASSAGE_LEVEL, b"\x02"),
    ),
)
ALYA: Final = Profile(
    WireFormat.ALYA,
    (0x01, 0x02, 0x03),
    ((0, "head", 1), (50, "foot", 1), (100, "timer", 10), (150, "pattern", 1)),
    (
        (0, Op.READ_MASSAGE_LEVEL, b"\x01"),
        (100, Op.READ_MASSAGE_LEVEL, b"\x02"),
        (200, Op.READ_MASSAGE_STATE, b""),
        (300, Op.READ_MASSAGE_TIME, b""),
    ),
)
@dataclass(frozen=True, slots=True)
class Layout:
    """The catalog labels map to one-based motor ports without compacting holes."""

    slots: tuple[str | None, ...]
    light: bool = False
    massage: bool = False
    name: str = ""

    @property
    def settings(self) -> dict[str, int | bool]:
        return {
            CONF_MOTOR_COUNT: len(self.slots),
            CONF_HAS_LIGHT: self.light,
            CONF_HAS_MASSAGE: self.massage,
        }


MOTOR_LABELS: Final = {
    "back": "Head",
    "legs": "Foot",
    "pillow": "Head tilt",
    "lumbar": "Lumbar",
    "stand": "Stand",
    "lift": "Lift",
    "rotate": "Rotate",
    "lumbar_upper": "Upper lumbar",
    "lumbar_lower": "Lower lumbar",
}
HEAD_FOOT_SLOTS: Final = ("back", "legs")
HEAD_FOOT_TILT_LUMBAR: Final = (*HEAD_FOOT_SLOTS, "pillow", "lumbar")
CATALOG: Final = {
    "0104": Layout(HEAD_FOOT_SLOTS),
    "0105": Layout(HEAD_FOOT_SLOTS, massage=True),
    "0111": Layout(HEAD_FOOT_SLOTS),
    "0112": Layout(HEAD_FOOT_SLOTS, light=True, massage=True),
    "0113": Layout(HEAD_FOOT_TILT_LUMBAR, light=True, massage=True),
    "1125": Layout(HEAD_FOOT_SLOTS, light=True),
    "2230": Layout(HEAD_FOOT_SLOTS, light=True, massage=True),
    "2231": Layout(HEAD_FOOT_SLOTS, light=True, massage=True),
    "2254": Layout(HEAD_FOOT_SLOTS, massage=True),
    "4422": Layout(HEAD_FOOT_TILT_LUMBAR),
    "4423": Layout(HEAD_FOOT_TILT_LUMBAR, light=True, massage=True),
    "4434": Layout((*HEAD_FOOT_SLOTS, "lift", None), light=True, massage=True),
    "4435": Layout(HEAD_FOOT_TILT_LUMBAR, light=True, massage=True),
    "4442": Layout((*HEAD_FOOT_SLOTS, None, "lumbar"), light=True, massage=True),
    "5515": Layout((*HEAD_FOOT_SLOTS, "stand", "lift", "rotate"), True, True, "Rondure Rt02 Rotobed"),
    "5517": Layout((*HEAD_FOOT_SLOTS, "pillow", "lumbar_upper", "lumbar_lower"), True, True),
    "8203": Layout(HEAD_FOOT_SLOTS),
    "A205": Layout(HEAD_FOOT_SLOTS),
    "A206": Layout(HEAD_FOOT_SLOTS, name="Alya"),
}
REST_ASSIST: Final = Profile(
    WireFormat.REST_ASSIST,
    MEMORY_MODES,
    ((0, "head", 1), (50, "foot", 1), (100, "pattern", 1), (150, "timer", 10)),
    (
        (0, Op.READ_MASSAGE_LEVEL, b"\x01"),
        (100, Op.READ_MASSAGE_LEVEL, b"\x02"),
        (200, Op.READ_MASSAGE_STATE, b""),
        (300, Op.READ_MASSAGE_TIME, b""),
    ),
    name_code_start=8,
    execution=ExecutionCapabilities(
        hold="stream", concurrent=frozenset(f"motor:{motor}" for motor in MOTOR_LABELS)
    ),
)


def selected_profile(variant: str | None) -> Profile:
    if variant == REST_ASSIST_VARIANT:
        return REST_ASSIST
    return ALYA if variant == ALYA_VARIANT else COMFORT


def model_from_name(name: str | None, profile: Profile) -> str | None:
    """The original Dart substring is indexed by UTF-16 code units."""
    if not name:
        return None
    name_bytes = name.encode("utf-16-le", errors="surrogatepass")
    if len(name_bytes) < 24:
        return None
    code = name_bytes[profile.name_code_start * 2:24].decode("utf-16-le", errors="surrogatepass")
    return code if code in CATALOG else None


ALARM_ACTIONS: Final = {
    "flat": 3,
    "zero_g": 4,
    "reading": 5,
    "tv": 6,
    "anti_snore": 7,
    "memory_1": 8,
    "memory_2": 9,
    "memory_3": 10,
    "stretch": 11,
    "backrest": 12,
}
