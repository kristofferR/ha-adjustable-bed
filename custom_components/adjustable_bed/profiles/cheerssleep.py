"""CheersSleep model routing and wire timing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ..beds.cheerssleep.catalog import MODELS as MODELS
from ..beds.cheerssleep.catalog import Model as Model
from ..beds.cheerssleep.catalog import advertisement as advertisement
from ..codec import cheerssleep as codec
from ..execution import STREAM_HOLD, ExecutionCapabilities


@dataclass(frozen=True, slots=True)
class CheersSleepProfile:
    key: codec.Format
    execution: ExecutionCapabilities
    refresh_ms: int = 100
    release_ms: int = 0

    @property
    def frames(self) -> dict[str, bytes]:
        if self.key == "p1":
            return {"head_up": codec.p1(2, 1, 257), "stop": codec.p1(3, 1, 256)}
        return {"head_up": self.normal(1), "stop": self.normal(0), "query": codec.query()}

    def normal(self, key: int, selected: int = 0) -> bytes:
        return codec.normal(key, selected, order="little" if self.key == "p3" else "big")


PROFILES: Final = {
    "p1": CheersSleepProfile("p1", ExecutionCapabilities(hold="latched"), release_ms=120),
    "p2": CheersSleepProfile("p2", STREAM_HOLD),
    "p3": CheersSleepProfile("p3", STREAM_HOLD),
}


# (up, down, release). The split foot is intentionally shared.
P1_AXES: Final = {
    "all": (0x110, 0x111, 1),
    "back": (0x101, 0x102, 0x100),
    "legs": (0x105, 0x106, 0x104),
    "lumbar": (0x109, 0x10A, 0x108),
}
P1_SPLIT: Final = {
    1: {
        "all": (0x6444, 0x6445, 0x6443),
        "back": (0x6401, 0x6402, 0x6400),
        "lumbar": (0x6407, 0x6408, 0x6406),
        "legs": (0x640D, 0x640E, 0x640C),
    },
    2: {
        "all": (0x6456, 0x6457, 0x6455),
        "back": (0x6404, 0x6405, 0x6403),
        "lumbar": (0x640A, 0x640B, 0x6409),
        "legs": (0x640D, 0x640E, 0x640C),
    },
}
P2_AXES: Final = {
    "back": (1, 2),
    "legs": (4, 8),
    "lumbar": (16, 32),
    "lift_head": (64, 128),
    "lift_foot": (256, 512),
    "lift": (320, 640),
}
_STORAGE: Final = {"storage_lift": (0x10, 0x20)}
_SPLIT_BACKS: Final = {"left_back": (1, 2), "right_back": (4, 8)}
_NECK_BED: Final = {"neck": (1, 2), "back": (4, 8), "lumbar": (16, 32), "legs": (64, 128)}
_TWO_MOTORS: Final = {"back": (1, 2), "legs": (4, 8), "all": (5, 10)}
_Y: Final = {**_SPLIT_BACKS, "legs": (16, 32), "all": (21, 42)}
P3_AXES: Final = {
    288: _STORAGE,
    289: {**_SPLIT_BACKS, **_STORAGE},
    290: _Y,
    291: _Y,
    292: _NECK_BED,
    293: _NECK_BED,
    294: {"back": (4, 8), "legs": (64, 128), "all": (68, 136)},
    295: {"back": (1, 2), "lumbar": (4, 8), "legs": (16, 32), "all": (21, 42)},
    296: _TWO_MOTORS,
    297: _TWO_MOTORS,
}
P3_LEFT_AXES: Final = {"back": (1, 2), "legs": (64, 128), "all": (65, 130)}
LEFT_KEY_BIT: Final = 0x40000000
SONIC_MODE_HOLD_MS: Final = 3000
SONIC_RELEASE_MS: Final = 120
SONIC_QUERY_MS: Final = 200
TRACK_INTERVAL_MS: Final = 400
COLOR_EDIT_MS: Final = 2500
AUDIO_EDIT_MS: Final = 1500
TAB_POLL_SECONDS: Final = 1.0
PRESETS: Final = {"anti_snore": (0x301, 0x8000), "tv": (0x302, 0x4000), "zero_g": (0x303, 0x1000)}
SONIC: Final = {
    "sonic_back": 0x303,
    "sonic_foot": 0xC03,
    "sonic_toggle": 0x3C,
    "sonic_mode_1": 0xCC,
    "sonic_mode_2": 0x30C,
    "sonic_switch": 0xC0C,
}
# Setting 11 channels the AS music page steps while held: value 1 up, 0 down.
AS_STEPS: Final = {"sonic": 2, "volume": 1, "bass": 3}
# The bed speaker's AS music page taps: setting 11 (channel, value). Play is
# value 2 and pause 3; the page picks one from the playing flag in D0 byte 9.
AS_MUSIC: Final = {
    "previous_track": (0, 0),
    "next_track": (0, 1),
    "music_toggle": (1, 3),
    "bass_toggle": (3, 3),
}
AS_PLAY: Final = (0, 2)
AS_PAUSE: Final = (0, 3)
# The I/HI music page: playback as normal keys, sliders 0..100 on setting 11 channels.
I_MUSIC: Final = {"previous_track": 0x0F, "play_pause": 0xC3, "next_track": 0x33}
I_LEVELS: Final = {"sonic": 3, "volume": 1, "bass": 2}
AXIS_LABELS: Final = {
    "back": "back",
    "legs": "legs",
    "lumbar": "lumbar",
    "head": "head",
    "all": "cheerssleep_all",
    "lift_head": "cheerssleep_lift_head",
    "lift_foot": "cheerssleep_lift_foot",
    "lift": "cheerssleep_lift",
    "left_back": "left_back",
    "right_back": "right_back",
    "neck": "neck",
    "storage_lift": "storage_lift",
}

# Level0 is off. Wave intensities have no zero member and retain the right-head typo.
P1_STEADY: Final = {
    0: {"head": (0x123, 0x201, 0x202, 0x203), "foot": (0x124, 0x204, 0x205, 0x206)},
    1: {"head": (0x123, 0x201, 0x202, 0x203), "foot": (0x124, 0x204, 0x205, 0x206)},
    2: {"head": (0x133, 0x207, 0x208, 0x209), "foot": (0x134, 0x20A, 0x20B, 0x20C)},
}
P1_WAVE: Final = {
    0: {"head": (0x220, 0x221, 0x222), "foot": (0x228, 0x229, 0x22A)},
    1: {"head": (0x220, 0x221, 0x222), "foot": (0x228, 0x229, 0x22A)},
    2: {"head": (0x240, 0x2401, 0x242), "foot": (0x248, 0x249, 0x24A)},
}
P1_WAVE_MODE: Final = {0: (0x200, 0x230, 0x231), 1: (0x233, 0x230, 0x231), 2: (0x253, 0x250, 0x251)}
P2_MASSAGE: Final = {"head": 0x200000, "foot": 0x400000, "mode": 0x10000000}
P1_SETTINGS: Final = {"delay": 0x1101, "out_of_bed_setting": 0x1102, "snore_setting": 0x1103}
RGB_PREVIEW_MS: Final = {"rgb_preview": 200, "rgb2_preview": 150}
RGB_SAVE_MS: Final = 500
MAC_QUERY_ATTEMPTS: Final = 20
MAC_QUERY_INTERVAL_MS: Final = 120
YB_SPEEDS: Final = (0x201, 0x202, 0x203)
YB_TIMERS: Final = (300, 900)
