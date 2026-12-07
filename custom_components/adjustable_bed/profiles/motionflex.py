"""MotionFlex 1.0.2 models over the Richmat codec."""

from dataclasses import dataclass
from typing import Final

from ..execution import STREAM_HOLD
from .richmat import Button, RichmatProfile

TRANSPORTS: Final = ("w1", "n1", "w5", "w4", "w3", "w2")
REFRESH_MS: Final = 100
MENU_DELAY_S: Final = 0.3
LIGHT_DELAY_S: Final = 0.2
REPEAT_ALARM_PRESETS: Final = {"zero_g": 0x45, "anti_snore": 0x46, "memory_1": 0x2E}
REPEAT_ALARM_IDS: Final = range(1, 8)
REPEAT_ALARM_REFRESH_S: Final = 0.2
# The list is a stream of individual records with no observed end marker.
REPEAT_ALARM_READ_S: Final = 5.0
SCAN_KEYWORDS: Final = ("QRRM", "COOL", "MPE_", "209A", "BED-")
COMMON: Final[dict[Button, int]] = {
    "head_up": 0x24,
    "head_down": 0x25,
    "feet_up": 0x26,
    "feet_down": 0x27,
    "flat": 0x31,
    "zero_g": 0x45,
    "anti_snore": 0x46,
    "save_zero_g": 0x66,
    "save_anti_snore": 0x69,
}
_MASSAGE_MENU: Final[dict[Button, int]] = {
    "massage_mode": 0x48,
    "massage_off": 0x5E,
    "massage_timer_10": 0x5F,
    "massage_timer_20": 0x63,
    "massage_timer_30": 0x61,
}
MASSAGE: Final[dict[Button, int]] = {
    "massage_head_up": 0x4C,
    "massage_foot_up": 0x4E,
    **_MASSAGE_MENU,
}
COMBINED: Final[dict[Button, int]] = {"head_feet_up": 0x29, "head_feet_down": 0x2A}
LUMBAR: Final[dict[Button, int]] = {"lumbar_up": 0x3F, "lumbar_down": 0x40}
PILLOW: Final[dict[Button, int]] = {"pillow_up": 0x41, "pillow_down": 0x42}
# The music page a music-flagged product shows once the bed reports music
# support: its playback row and menu, one frame each. The Zen/USB switch
# (MUSIC_SOURCE) is a switch of its own.
MUSIC_PAGE: Final = {
    "previous_song": ("Previous track", 0xD2),
    "pause_play": ("Play or pause music", 0xD7),
    "next_song": ("Next track", 0xD3),
    "volume_up": ("Music volume up", 0xD4),
    "volume_down": ("Music volume down", 0xD5),
    "shake_mode": ("Music vibration mode", 0xD6),
    "bluetooth": ("Toggle Bluetooth music", 0xD8),
}
MUSIC_SOURCE: Final = 0xC4
# The Zen/USB switch ignores taps for 2 s, turns Bluetooth music on first when
# the page shows it off, and sends its source change 0.9 s after the tap.
MUSIC_SOURCE_GUARD_S: Final = 2.0
MUSIC_SOURCE_DELAY_S: Final = 0.9


@dataclass(frozen=True)
class Product:
    wire: RichmatProfile
    saves: tuple[tuple[str, int], ...]
    motor_count: int
    clock: bool = False
    legacy: bool = False
    repeat_alarm: bool = False
    music: bool = False

    @property
    def has_massage(self) -> bool:
        return "massage_off" in (self.wire.codes or {})


def _product(
    key: str,
    motor_count: int,
    codes: dict[Button, int],
    *,
    slots: int = 1,
    clock: bool = False,
    legacy: bool = False,
    repeat_alarm: bool = False,
    music: bool = False,
) -> Product:
    codes = {**COMMON, **codes}
    return Product(
        RichmatProfile(
            key="motionflex_" + key,
            transports=TRANSPORTS,
            execution=STREAM_HOLD,
            motor_repeat_ms=REFRESH_MS,
            pace_from_write_start=True,
            codes=codes,
            memory=((0x2E, 0x2B), (0x2F, 0x2C))[:slots],
        ),
        tuple(
            (name, code)
            for name, code in (("zero_g", 0x66), ("anti_snore", 0x69), ("tv", 0x64), ("lounge", 0x65))
            if name in codes
        ),
        motor_count,
        clock=clock,
        legacy=legacy,
        repeat_alarm=repeat_alarm,
        music=music,
    )


SERIES: Final = {
    "series_1": _product("series_1", 2, {**COMBINED, "tv": 0x58, "lounge": 0x59}),
    "series_2": _product("series_2", 2, {**COMBINED, **MASSAGE, "light_toggle": 0x3C}, slots=2),
    "series_3": _product(
        "series_3", 4, {**LUMBAR, **PILLOW, **MASSAGE, "light_off": 0x75},
        clock=True, repeat_alarm=True, music=True,
    ),
}

# Keep the previously shipped profiles available to existing entries.
_LEGACY_ACCESSORIES: Final[dict[Button, int]] = {
    "light_toggle": 0x3C,
    "light_off": 0x75,
    "massage_head": 0x4C,
    "massage_foot": 0x4E,
    **_MASSAGE_MENU,
}
PRODUCTS: Final = {
    "sn300": _product(
        "sn300", 2, {**COMBINED, **_LEGACY_ACCESSORIES, "tv": 0x58}, clock=True, legacy=True
    ),
    "sn500": _product(
        "sn500", 4, {**LUMBAR, **PILLOW, **_LEGACY_ACCESSORIES}, slots=0, clock=True, legacy=True
    ),
    "hc800": _product("hc800", 3, {**LUMBAR, **_LEGACY_ACCESSORIES}, clock=True, legacy=True),
    **SERIES,
}
SERIES_CHOICES: Final = {"series_1": "Series 1", "series_2": "Series 2", "series_3": "Series 3"}
CHOICES: Final = {"sn300": "SN300", "sn500": "SN500", "hc800": "HC800", **SERIES_CHOICES}
