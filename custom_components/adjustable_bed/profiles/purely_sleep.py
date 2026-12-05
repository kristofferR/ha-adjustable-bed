"""The twelve products admitted by Purely Sleep 2.0.1."""

from dataclasses import dataclass
from typing import Final

from ..execution import STREAM_HOLD
from .richmat import Button, RichmatProfile

SCAN_KEYWORDS: Final = (
    "QRRM", "COOL", "MPE_", "209A05", "208A14", "200U", "FC200", "200I",
    "400I", "800I", "L&P-", "L&P ", "Luffabenz",
)
MASSAGE_TIMERS: Final = {10: 0x5F, 20: 0x63, 30: 0x61}
LIGHT_TIMERS: Final = {
    "Always on": 0xFFFF,
    **{f"{seconds} s": seconds for seconds in range(30, 901, 30)},
}


@dataclass(frozen=True, kw_only=True)
class PurelyProfile(RichmatProfile):
    label: str
    saves: tuple[tuple[str, str, int], ...] = ()
    massage_minutes: tuple[int, ...] = ()
    split: bool = False
    rgb_strip: bool = False
    alarm_actions: tuple[str, ...] = ()


_MOTORS: Final[dict[Button, int]] = {
    "head_up": 0x24, "head_down": 0x25, "feet_up": 0x26, "feet_down": 0x27, "flat": 0x31,
}
_COMBINED: Final[dict[Button, int]] = {"head_feet_up": 0x29, "head_feet_down": 0x2A}
_PILLOW: Final[dict[Button, int]] = {"pillow_up": 0x3F, "pillow_down": 0x40}
_EXTENDED: Final[dict[Button, int]] = {**_PILLOW, "lumbar_up": 0x41, "lumbar_down": 0x42}
_NX_EXTENDED: Final[dict[Button, int]] = {
    "lumbar_up": 0x3F, "lumbar_down": 0x40, "pillow_up": 0x41, "pillow_down": 0x42,
}
_MASSAGE: Final[dict[Button, int]] = {
    "massage_head_up": 0x4C, "massage_foot_up": 0x4E, "massage_mode": 0x48,
}
_PRESETS: Final[dict[Button, tuple[str, int, int]]] = {
    "tv": ("TV", 0x58, 0x64),
    "anti_snore": ("Anti-snore", 0x46, 0x69),
    "lounge": ("Lounge", 0x59, 0x65),
    "zero_g": ("Zero gravity", 0x45, 0x66),
}
_NX_PRESETS: Final[tuple[Button, ...]] = ("tv", "anti_snore", "lounge", "zero_g")


def _product(
    code: str,
    label: str,
    axes: dict[Button, int] | None = None,
    presets: tuple[Button, ...] = (),
    *,
    light: bool = True,
    massage_off: int | None = 0x5E,
    massage_minutes: tuple[int, ...] = (10, 20, 30),
    two_memories: bool = True,
    split: bool = False,
    rgb_strip: bool = False,
    alarm_actions: tuple[str, ...] = (),
) -> PurelyProfile:
    codes = {**_MOTORS, **(axes or {}), **{key: _PRESETS[key][1] for key in presets}}
    if light:
        codes["light_toggle"] = 0x3C
    if massage_off is not None or massage_minutes:
        codes.update(_MASSAGE)
    if massage_off is not None:
        codes["massage_off"] = massage_off
    if rgb_strip:
        codes["light_off"] = 0x75
    return PurelyProfile(
        key=f"purely_sleep:{code}",
        label=f"{label} ({code})",
        execution=STREAM_HOLD,
        transports=("n1", "w1", "w2", "w3", "w4", "w5"),
        codes=codes,
        saves=tuple((key, _PRESETS[key][0], _PRESETS[key][2]) for key in presets),
        memory=((0x2E, 0x2B), (0x2F, 0x2C)) if two_memories else ((0x2E, 0x2B),),
        motor_repeat_ms=100,
        massage_minutes=massage_minutes,
        split=split,
        rgb_strip=rgb_strip,
        alarm_actions=alarm_actions,
    )


PROFILES: Final = {
    "UFRM": _product("UFRM", "PS300 / BT3000", _COMBINED, ("zero_g", "tv", "lounge")),
    "VERM": _product(
        "VERM", "PS650 / BT6500", _EXTENDED, ("tv", "zero_g", "anti_snore"),
        massage_off=0x61, massage_minutes=(),
    ),
    "F0RM": _product(
        "F0RM", "PS700", _PILLOW, ("zero_g", "anti_snore", "tv"),
        two_memories=False, rgb_strip=True,
        alarm_actions=("zero_g", "anti_snore", "memory_1", "tv"),
    ),
    "U5RM": _product("U5RM", "BT7000", _EXTENDED, ("zero_g", "anti_snore", "tv")),
    "VCRM": _product(
        "VCRM", "BT4000", _PILLOW, ("zero_g", "tv", "lounge"), massage_off=None,
    ),
    "LFRM": _product(
        "LFRM", "PS650SH", _EXTENDED, ("tv", "zero_g", "anti_snore"), massage_minutes=(),
        alarm_actions=("tv", "zero_g", "anti_snore", "memory_1", "memory_2"),
    ),
    "JRRN": _product("JRRN", "NXPS300", _COMBINED, _NX_PRESETS),
    "JSRN": _product("JSRN", "NXPS300SH", _COMBINED, _NX_PRESETS, split=True),
    "JMRN": _product("JMRN", "NXPS650", _NX_EXTENDED, _NX_PRESETS),
    "JNRN": _product("JNRN", "NXPS650SH", _NX_EXTENDED, _NX_PRESETS, split=True),
    "JLRN": _product(
        "JLRN", "NXPS200", _COMBINED, _NX_PRESETS,
        light=False, massage_off=None, massage_minutes=(), two_memories=False,
    ),
    "VJRM": _product(
        "VJRM", "PS200", light=False, massage_off=None, massage_minutes=(), two_memories=False,
    ),
}
PRODUCT_CHOICES: Final = {code: profile.label for code, profile in PROFILES.items()}

INITIALIZATION: Final = (
    ("deviceFunctionItemExitLimit", 0),
    ("deviceFunctionItemCheckClock", 1),
    ("deviceFunctionItemCheckLight", 1),
    ("deviceFunctionItemCheckSnore", 0),
    ("deviceFunctionItemCheckDetection", 0),
    ("deviceFunctionItemQueryVersion", 0),
)
VERSION_ONE_QUERIES: Final = (
    ("deviceFunctionVersionOneBedCurrentMode", 0),
    ("deviceFunctionVersionOneMotor1CurrentAngle", 1),
    ("deviceFunctionVersionOneMotor2CurrentAngle", 2),
    ("deviceFunctionVersionOneMotor3CurrentAngle", 3),
    ("deviceFunctionVersionOneMotor4CurrentAngle", 4),
    ("deviceFunctionVersionOneCurrentMassageMode", 0),
    ("deviceFunctionVersionOneCurrentBedLightStatus", 0),
)
