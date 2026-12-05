"""The explicitly selected single-receiver routes of Thomas Cole Sleep 1.0.1."""

from dataclasses import dataclass, replace
from typing import Final

from ..codec import richmat as codec
from .richmat_thomas_catalog import CALENDAR_ROWS, MASSAGE_ROWS, MEMORY_ROWS

APP: Final = "thomas"
WAIST_ONLY: Final = "waist"
MOTOR_GROUP: Final = "richmat_thomas_motor_group"
MOTOR_GROUPS: Final = {"single": "Single", "sync": "Synchronized", "split": "Split"}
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
    legacy_memories: tuple[tuple[str, int, int | None], ...] = ()
    legacy_angles: tuple[tuple[int, str, int, int], ...] = ()
    rgb_page: bool = False
    aroma: bool = False
    calendar: tuple[int, ...] = ()
    typed_massage: bool = False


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

ORIGINAL_LAYOUTS: Final = {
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

_LEGACY_ANGLE_ROWS: Final = {
    "3i_2": ((0, "Back", 180, 1), (1, "Foot", 180, 2)),
    "4i_2": ((0, "Back", 35, 1), (1, "Foot", 30, 2)),
    "4i": ((0, "Back", 35, 0), (1, "Foot", 30, 1)),
    "4it": ((0, "Back", 75, 0), (1, "Foot", 30, 1), (2, "Pillow", 25, 2)),
    "5i": ((0, "Back", 70, 0), (1, "Foot", 45, 1)),
    "6i": ((0, "Back", 70, 0), (1, "Foot", 45, 1), (2, "Pillow", 25, 2)),
    **dict.fromkeys(("7i", "7irm", "amrn"), ((0, "Back", 70, 0), (1, "Foot", 45, 1), (3, "Pillow", 25, 3))),
    **{
        key: ((0, "Back", back, 0), (1, "Foot", foot, 1))
        for key, back, foot in (
            ("cerm", 58, 42), ("elrm", 59, 34), ("kwrm", 64, 43), ("lprm", 64, 43)
        )
    },
}
TYPED_MASSAGE: Final = frozenset(["4i", "4i_2", "4it", "5i", "6i", "7i", "7irm", "amrn", "kwrm", "lprm"])
TYPED_FIVE_MEMORIES: Final = frozenset(["3i", "4i", "4it", "5i", "6i", "7i", "7irm", "amrn"])
MOTOR_MODE_LAYOUTS: Final = frozenset(("2i", "3i", "4i"))
_RGB_LAYOUTS: Final = frozenset(["cfrm", "dtrm", "dzrn", "e1rm", "eerm", "efrm", "gkrm", "glrm", "gqrm", "virm", "zqrm"])
_BUTTON_LIGHTS: Final = frozenset(["a2rn", "a3rn", "a5rn", "a6rn", "adrn", "aern", "afrn", "airn", "alrn", "amrn", "b3rn", "b4rn", "bfrn", "birn", "bnrn", "born", "burn", "cern", "cgrn", "cjrn", "crrn", "csrn", "czrn", "d1rn", "ddrn", "dnrn", "e4rn", "f0rm", "fhrm", "fmrm", "fnrm", "g9rm", "garm", "gsrm", "harm", "hbrm", "hrrm", "hwrm", "hxrm", "hyrm", "j2rm", "j3rm", "j8rm", "jmrm", "jtrm", "jurm", "jxrm", "k5rm", "k6rm", "kgrm", "khrm", "kprm", "krrm", "ksrm", "kurm", "l4rm", "l6rm", "ldrm", "lerm", "m8rm", "mvrm", "mwrm", "mxrm", "n4rm", "vsrm", "yarm"])
_AROMA_LAYOUTS: Final = frozenset(("uyrm", "vyrm"))
_SET_LOCK: Final = frozenset(("cfrm", "a5rn", "afrn", "garm"))
_EXTRA_AXES: Final = (
    ("c5rn", ("ALL_MOTORS", 0x56, 0x57)),
    ("b4rm b9rm gorm isrm orrm p2rm vrrm vzrm whrm wtrm zr70 zr80", ("LIFT", 0x43, 0x44)),
    ("p2rm zr70 zr80", ("PILLOW_LUMBAR_BOTH_TILT", 0x5B, 0x5C)),
    ("e6rm m5rm", ("MOTOR6", 0x73, 0x74)),
)
_MASSAGE_LABELS: Final = {
    0x32: "Head massage on/off",
    0x33: "Foot massage on/off",
    0x36: "Massage speed up",
    0x37: "Massage speed down",
    0x38: "Pulse massage",
    0x39: "Wave massage",
    0x3A: "Constant massage",
    0x47: "Massage off",
    0x48: "Massage mode",
    0x4C: "Head massage intensity up",
    0x4D: "Head massage intensity down",
    0x4E: "Foot massage intensity up",
    0x4F: "Foot massage intensity down",
    0x5D: "Head and foot massage on",
    0x5E: "Head and foot massage off",
    0x5F: "10 minutes",
    0x61: "30 minutes",
    0x63: "20 minutes",
    0x67: "Massage intensity 1",
    0xAF: "Massage intensity 2",
    0x68: "Massage intensity 3",
    0x9C: "Heating off",
    0x9D: "Heating low",
    0x9E: "Heating medium",
    0x9F: "Heating high",
    0xA1: "Heating 30 minutes",
    0xA2: "Heating 60 minutes",
}
_MEMORY_LABELS: Final = {
    "ZG": "Zero gravity",
    "SNORE": "Anti-snore",
    "TV": "TV",
    "LOUNGE": "Lounge",
    "YOGA": "Yoga",
    "LUMBAR": "Lumbar position",
    "RELAX": "Relax",
    "FLAT2": "Flat position 2",
    "HEAD_UP_ONLY": "Raise head only",
    "FOOT_UP_ONLY": "Raise foot only",
    "HEAD_UP_FOOT_UP": "Raise head and foot",
    "HEAD_UP_FOOT_DOWN": "Raise head and lower foot",
    "HEAD_DOWN_FOOT_UP": "Lower head and raise foot",
    **{f"M{slot}": f"Memory {slot}" for slot in range(1, 6)},
}


def _layouts() -> dict[str, Layout]:
    memory = {key: row for keys, row in MEMORY_ROWS for key in keys.split()}
    massage = {key: row for keys, row in MASSAGE_ROWS for key in keys.split()}
    calendar = {key: row for keys, row in CALENDAR_ROWS for key in keys.split()}
    axes: dict[str, list[tuple[str, int, int]]] = {}
    for keys, axis in _EXTRA_AXES:
        for key in keys.split():
            axes.setdefault(key, []).append(axis)
    keys = (
        ORIGINAL_LAYOUTS.keys() | memory.keys() | massage.keys() | calendar.keys() | axes.keys()
        | _LEGACY_ANGLE_ROWS.keys() | TYPED_FIVE_MEMORIES | TYPED_MASSAGE
        | _RGB_LAYOUTS | _BUTTON_LIGHTS | _AROMA_LAYOUTS | _SET_LOCK
    )
    result = {}
    for key in sorted(keys):
        layout = ORIGINAL_LAYOUTS.get(key, Layout(key.upper()))
        reset = next((code for name, code, _save in memory.get(key, ()) if name == "FACTORY_RESET"), None)
        legacy_memories = tuple(
            (
                "Lactation position" if name == "M5" and key in ("hnrm", "k3rm")
                else "Movie mode" if name == "TV" and key == "earm"
                else _MEMORY_LABELS[name],
                code, save,
            )
            for name, code, save in memory.get(key, ())
            if name != "FACTORY_RESET"
        )
        result[key] = replace(
            layout,
            motors=(*layout.motors, *axes.get(key, ())),
            legacy_memories=legacy_memories,
            legacy_angles=_LEGACY_ANGLE_ROWS.get(key, ()),
            color_page=key in _BUTTON_LIGHTS,
            rgb_page=key in _RGB_LAYOUTS,
            child_lock=0x84 if key in _SET_LOCK else None,
            factory_reset=reset if reset is not None else layout.factory_reset,
            massage=tuple((_MASSAGE_LABELS[code], code) for code in massage.get(key, ())),
            typed_massage=key in TYPED_MASSAGE,
            aroma=key in _AROMA_LAYOUTS,
            calendar=calendar.get(key, ()),
        )
    return result


LAYOUTS: Final = _layouts()
EXAMPLE_LAYOUTS: Final = (
    *ORIGINAL_LAYOUTS, "4i_2", "b1rn", "c5rn", "cfrm", "e6rm", "hsrm", "p2rm", "uyrm", "zqrm",
)
