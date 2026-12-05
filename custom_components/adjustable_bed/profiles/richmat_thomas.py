"""The explicitly selected single-receiver routes of Thomas Cole Sleep 1.0.1."""

from dataclasses import dataclass
from typing import Final

from ..codec import richmat as codec

APP: Final = "thomas"
WAIST_ONLY: Final = "waist"
VERSION_PROBE_DELAY: Final = 0.1
VERSION_WAIT: Final = 0.3
INIT_INTERVALS: Final = {"0000": 0.3, "0001": 0.4, "0002": 0.3}
MUSIC_QUERY: Final = codec.function(1, action="deviceFunctionItemCheckMusic")
KEEP_MS: Final = 100


@dataclass(frozen=True, slots=True)
class Layout:
    label: str
    motors: tuple[tuple[str, int, int], ...] = ()
    flat: int | None = None
    memory: tuple[tuple[int, int], ...] = ()
    presets: tuple[tuple[str, int, int], ...] = ()
    massage: tuple[tuple[str, int], ...] = ()
    light: int | None = None
    child_lock: int | None = None
    color_page: bool = False
    alarm: tuple[int, ...] = ()
    snore: bool = False
    angles: tuple[tuple[int, str, int], ...] = ()
    intensity: bool = False
    combined_up: int | None = None
    synchronize: int | None = None
    factory_reset: int | None = None


_HEAD_FOOT: Final = (("HEAD", 0x24, 0x25), ("FOOT", 0x26, 0x27))
_COMBINED: Final = (*_HEAD_FOOT, ("HEAD_FOOT_BOTH", 0x29, 0x2A))
_MEMORY: Final = ((0x2E, 0x2B), (0x2F, 0x2C))
_THREE_MEMORIES: Final = (*_MEMORY, (0x30, 0x2D))
_ZERO_G: Final = ("Zero gravity", 0x45, 0x66)
_ANTI_SNORE: Final = ("Anti-snore", 0x46, 0x69)
_TV: Final = ("TV", 0x58, 0x64)
_MASSAGE: Final = (
    ("Massage mode", 0x48),
    ("10 minutes", 0x5F),
    ("20 minutes", 0x63),
    ("30 minutes", 0x61),
)
_TWO_ZONE_MASSAGE: Final = (
    ("Head massage intensity up", 0x4C),
    ("Foot massage intensity up", 0x4E),
    ("Head and foot massage off", 0x5E),
    *_MASSAGE,
)
_IDEA_ANGLES: Final = ((1, "Back", 180), (2, "Foot", 180))

LAYOUTS: Final = {
    "6brm": Layout("6BRM", _COMBINED),
    "y5rm": Layout("Y5RM", _HEAD_FOOT, 0x31, _MEMORY),
    "garm": Layout(
        "GARM",
        (*_HEAD_FOOT, ("PILLOW", 0x41, 0x42), ("LUMBAR", 0x3F, 0x40), ("MOTOR5", 0x71, 0x72)),
        0x31,
        _MEMORY[:1],
        massage=(
            *_TWO_ZONE_MASSAGE,
            ("Volume up", 0xD4),
            ("Volume down", 0xD5),
            ("Vibration mode", 0xD6),
            ("Toggle audio Bluetooth", 0xD8),
        ),
        light=0x3C,
        child_lock=0x84,
        color_page=True,
        alarm=(0x2E,),
        snore=True,
    ),
    "uzrm": Layout(
        "UZRM",
        _COMBINED,
        0x31,
        _THREE_MEMORIES,
        (_ZERO_G, _TV, ("Lounge", 0x59, 0x65)),
        (("Massage intensity up", 0x34), *_MASSAGE),
        factory_reset=0x62,
    ),
    "earm": Layout(
        "EARm",
        _HEAD_FOOT,
        0x31,
        _MEMORY,
        (_ZERO_G, _ANTI_SNORE, ("Movie mode", 0x58, 0x64)),
        _TWO_ZONE_MASSAGE,
        light=0x3C,
        alarm=(0x45, 0x46, 0x58, 0xF0, 0x2E, 0x2F),
    ),
    "acrn": Layout("ACRN", _HEAD_FOOT, 0x31, synchronize=0xBC),
    "l7rm": Layout("L7RM", _HEAD_FOOT, 0x31, synchronize=0xBC),
    "2i": Layout("2i", _HEAD_FOOT, 0x31, _MEMORY[:1], alarm=(0x2E,), angles=_IDEA_ANGLES),
    "3i": Layout("3i", _HEAD_FOOT, 0x31, _MEMORY, (_ZERO_G,), alarm=(0x2E,), angles=_IDEA_ANGLES),
    "4i": Layout(
        "4i",
        _HEAD_FOOT,
        0x31,
        _THREE_MEMORIES,
        (_ZERO_G, _ANTI_SNORE, _TV),
        (("Head and foot massage off", 0x5E), *_MASSAGE),
        light=0x3C,
        alarm=(0x2E,),
        angles=((1, "Back", 35), (2, "Foot", 30)),
        intensity=True,
        combined_up=0x29,
    ),
    WAIST_ONLY: Layout("Waist mattress only"),
}
