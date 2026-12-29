"""The selectable and restored layouts in 智能床遥控器 1.0.6."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Final

from ..codec import richmat as codec
from ..const import BED_TYPE_RICHMAT_CLASSIC_APPS
from ..execution import STREAM_HOLD
from .richmat import RichmatProfile

APP: Final = "blbm"
NAME: Final = "智能床遥控器 (Richmat)"
RESTORED_LAYOUT: Final = "bed_2"
RECEIVER_ERROR: Final = "richmat_blbm_gatt"
TICK_MS: Final = 100
STARTUP_MS: Final = 200
LONG_PRESS_MS: Final = 3000
ALARM_SPACING_MS: Final = 50
ALARM_QUALIFIER: Final = 0x85
STARTUP: Final = codec.frame(codec.BED, 2, 1, 0)
ALARM_ON: Final = codec.frame(codec.BED, 7, 1, 1)
ALARM_OFF: Final = codec.frame(codec.BED, 7, 1, 2)

_PROFILE = RichmatProfile(
    key=APP,
    transports=(),
    execution=STREAM_HOLD,
    motor_repeat_ms=TICK_MS,
    codes=MappingProxyType({
        "head_up": 0x24, "head_down": 0x25, "feet_up": 0x26, "feet_down": 0x27,
        "flat": 0x31, "zero_g": 0x45, "anti_snore": 0x46,
    }),
    memory=((0x2E, 0x2B), (0x2F, 0x2C)),
)


@dataclass(frozen=True, slots=True)
class Layout:
    label: str
    profile: RichmatProfile
    long_press_presets: tuple[tuple[str, str, int], ...] = ()


LAYOUTS: Final[Mapping[str, Layout]] = MappingProxyType({
    "bed_0": Layout("Bed 0 (0号床)", _PROFILE, (
        ("zero_g", "Zero gravity long press", 0x66),
        ("anti_snore", "Anti-snore long press", 0x69),
    )),
    "bed_1": Layout("Bed 1 (1号床)", replace(_PROFILE, memory=(*_PROFILE.memory, (0x30, 0x2D)))),
    # The app only loads this layout when restoring its exact saved scene ID.
    RESTORED_LAYOUT: Layout("Bed 2 (2号床, restored app layout)", _PROFILE),
})

# The local-name prefix admits a receiver to the picker without selecting a layout.
SCAN_PREFIXES: Final = (
    "6BRM", "6CRM", "6DRM", "6ERM", "6FRM", "A0RM", "A1RM", "A3RM", "A6RM", "A7RM",
    "A8RM", "AARM", "ABRM", "ACRM", "ADRM", "AHRM", "AIRM", "AJRM", "AKRM", "B0RM",
    "B2RM", "B3RM", "B4RM", "B5RM", "B6RM", "B6RU", "B7RM", "B8RM", "B8TT", "B9RM",
    "BARM", "BBRM", "BCRM", "BDRM", "BERM", "BFRM", "BGRM", "BHRM", "BIRM", "BJRM",
    "BKRM", "BMRM", "BPRM", "D0RM", "D2RM", "D4RM", "D5RM", "D6RM", "D7RM", "FC20",
    "GMRM", "I0RM", "I1RM", "I2RM", "I3RM", "I4RM", "I5RM", "I6RM", "I7RM", "I8RM",
    "I9RM", "IARM", "IBRM", "ICRM", "IDRM", "IERM", "IFRM", "IGRM", "IHRM", "IIRM",
    "IJRM", "IKRM", "IMRM", "INRM", "IORM", "IPRM", "IQRM", "IRRM", "M3RM", "M4RM",
    "M6RM", "M7RM", "M9RM", "MARM", "MLRM", "MRRM", "O1RM", "O4RM", "O8RM", "O9RM",
    "OPRM", "OQRM", "ORRM", "OSRM", "OTRM", "OVRM", "OWRM", "OXRM", "OYRM", "P0RM",
    "P1RM", "P3RM", "P4RM", "P5RM", "P6RM", "P9RM", "R5RM", "S9RM", "SARM", "T0RM",
    "T2RM", "T4RM", "T5RM", "T6RM", "T7RM", "T8RM", "T9RM", "TLRM", "TWRM", "TZRM",
    "U1RM", "U2RM", "U4RM", "U5RM", "U7RM", "U8RM", "U9RM", "UARM", "UBRM", "UCRM",
    "UERM", "UFRM", "UGRM", "UHRM", "UIRM", "UJRM", "UKRM", "ULRM", "UMRM", "UNRM",
    "UORM", "UPRM", "UQRM", "URRM", "UTRM", "UVRM", "UWRM", "UXRM", "UYRM", "V0RM",
    "V1RM", "V2RM", "V3RM", "V4RM", "V5RM", "V6RM", "V7RM", "V8RM", "V9RM", "VARM",
    "VBRM", "VCRM", "VDRM", "VERM", "VFRM", "VGRM", "VHRM", "VIRM", "VJRM", "VKRM",
    "VLRM", "VMRM", "VNRM", "VORM", "VPRM", "VQRM", "VSRM", "VTRM", "VURM", "VVRM",
    "VWRM", "VXRM", "VYRM", "VZRM", "W0RM", "W1RM", "W2RM", "W3RM", "W4RM", "W5RM",
    "W6RM", "W7RM", "W8RM", "W9RM", "WARM", "WBRM", "WCRM", "WDRM", "WERM", "WGRM",
    "WHRM", "WIRM", "WMRM", "WNRM", "WORM", "WRRM", "WSRM", "WTRM", "WURM", "WVRM",
    "WWRM", "WZRM", "X0RM", "X1RM", "X2RM", "Y1RM", "Y2RM", "Y3RM", "Y5RM", "Y7RM",
    "Y8RM", "Y9RM", "YARM", "YBRM", "YCRM", "YDRM", "YERM", "YFRM", "YGRM", "YHRM",
    "YIRM", "YJRM", "YKRM", "YLRM", "YMRM", "YNRM", "YORM", "YPRM", "ZQRM", "ZR00",
    "ZR01", "ZR10", "ZR11", "ZR12", "ZR20", "ZR21", "ZR30", "ZR40", "ZR50", "ZR51",
    "ZR60", "ZRA1", "ZRI0", "QRRM",
)


def is_route(bed_type: str | None, variant: str | None) -> bool:
    return bed_type == BED_TYPE_RICHMAT_CLASSIC_APPS and variant == APP
