"""The explicitly selected single-receiver routes of Thomas Cole Sleep 1.0.1."""

from dataclasses import dataclass
from typing import Final

from ..codec import richmat as codec
from .richmat_thomas_catalog import (
    CALENDAR_ROWS,
    MASSAGE_ROWS,
    MEMORY_ROWS,
    MODE_ROWS,
    MOTOR_ROWS,
    TYPED_ROWS,
)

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
class Surface:
    motors: tuple[tuple[str, int | None, int | None], ...] = ()
    buttons: tuple[tuple[str, int], ...] = ()
    memories: tuple[tuple[str, int, int | None], ...] = ()
    massage: tuple[tuple[str, int], ...] = ()
    angles: tuple[tuple[int, str, int, int], ...] = ()
    intensity: bool = False

    def button(self, key: str) -> int | None:
        return next((code for name, code in self.buttons if name == key), None)

    @property
    def factory_reset(self) -> int | None:
        return next((code for name, code, _ in self.memories if name == "Factory reset"), None)

    @property
    def combined_up(self) -> int | None:
        return next((up for name, up, down in self.motors if name == "HEAD_FOOT_BOTH" and down is None), None)


_EMPTY: Final = Surface()


@dataclass(frozen=True, slots=True)
class Layout:
    label: str
    standard: Surface = _EMPTY
    first: Surface | None = None
    second: Surface | None = None
    modes: tuple[tuple[str, tuple[str, ...]], ...] = ()
    color_page: bool = False
    rgb_page: bool = False
    aroma: bool = False
    alarm: tuple[int, ...] = ()
    snore: bool = False
    calendar: tuple[int, ...] = ()

    def surface(self, route: str) -> Surface:
        if route == "L":
            return self.standard
        return (self.second if route == "D" else self.first) or _EMPTY


_RGB_LAYOUTS: Final = frozenset(["cfrm", "dtrm", "dzrn", "e1rm", "eerm", "efrm", "gkrm", "glrm", "gqrm", "virm", "zqrm"])
_BUTTON_LIGHTS: Final = frozenset(["a2rn", "a3rn", "a5rn", "a6rn", "adrn", "aern", "afrn", "airn", "alrn", "amrn", "b3rn", "b4rn", "bfrn", "birn", "bnrn", "born", "burn", "cern", "cgrn", "cjrn", "crrn", "csrn", "czrn", "d1rn", "ddrn", "dnrn", "e4rn", "f0rm", "fhrm", "fmrm", "fnrm", "g9rm", "garm", "gsrm", "harm", "hbrm", "hrrm", "hwrm", "hxrm", "hyrm", "j2rm", "j3rm", "j8rm", "jmrm", "jtrm", "jurm", "jxrm", "k5rm", "k6rm", "kgrm", "khrm", "kprm", "krrm", "ksrm", "kurm", "l4rm", "l6rm", "ldrm", "lerm", "m8rm", "mvrm", "mwrm", "mxrm", "n4rm", "vsrm", "yarm"])
_AROMA_LAYOUTS: Final = frozenset(("uyrm", "vyrm"))

_ALARMS: Final = {
    "garm": (0x2E,),
    "earm": (0x45, 0x46, 0x58, 0xF0, 0x2E, 0x2F),
    "2i": (0x2E,),
    "3i": (0x2E,),
    "4i": (0x2E,),
}
_LABELS: Final = {"earm": "EARm", "2i": "2i", "3i": "3i", "4i": "4i"}
# The legacy massage page's music cards: previous/next (D2/D3), volume (D4/D5),
# pause/start (D7) and vibration mode (D6). The other music functions a surface
# lists (B7-B9, D8, C4) render as a massage-intensity card instead.
_VOLUME: Final = (("Volume+", 0xD4), ("Volume-", 0xD5))
_VIBRATION: Final = (("Vibration Mode", 0xD6),)
_PAUSE: Final = (("Pause/Start", 0xD7),)
_TRACKS: Final = (("Previous", 0xD2), ("Next", 0xD3))
_MUSIC: Final = {
    **dict.fromkeys(["a5rn", "afrn", "dtrm", "garm", "gkrm", "glrm", "gqrm", "hwrm", "hyrm", "ltrm"], _VOLUME + _VIBRATION),
    **dict.fromkeys(["alrn", "amrn", "born", "crrn", "ddrn", "hxrm", "kgrm"], _VOLUME + _PAUSE + _VIBRATION),
    **dict.fromkeys(
        ["aern", "d1rn", "e2rn", "fgrm", "fmrm", "fnrm", "k5rm", "mprm"], _TRACKS + _VOLUME + _PAUSE + _VIBRATION
    ),
}


def _layouts() -> dict[str, Layout]:
    motor = {key: row for keys, row in MOTOR_ROWS for key in keys.split()}
    memory = {key: row for keys, row in MEMORY_ROWS for key in keys.split()}
    massage = {key: row for keys, row in MASSAGE_ROWS for key in keys.split()}
    modes = {key: row for keys, row in MODE_ROWS for key in keys.split()}
    calendar = {key: row for keys, row in CALENDAR_ROWS for key in keys.split()}
    typed = {identity: Surface(*row) for identity, row in TYPED_ROWS.items()}
    result: dict[str, Layout] = {
        key: Layout(
            _LABELS.get(key, key.upper()),
            Surface(*motor[key], memory[key], massage[key] + _MUSIC.get(key, ())),
            typed.get((key, "C")),
            typed.get((key, "D")),
            modes[key],
            color_page=key in _BUTTON_LIGHTS,
            rgb_page=key in _RGB_LAYOUTS,
            aroma=key in _AROMA_LAYOUTS,
            alarm=_ALARMS.get(key, ()),
            snore=key == "garm",
            calendar=calendar.get(key, ()),
        )
        for key in sorted(motor)
    }
    result[WAIST_ONLY] = Layout("Waist mattress only")
    return result


LAYOUTS: Final = _layouts()
EXAMPLE_LAYOUTS: Final = (
    "6brm", "y5rm", "garm", "uzrm", "earm", "acrn", "l7rm", "2i", "3i", "4i", WAIST_ONLY,
    "4i_2", "b1rn", "c5rn", "cfrm", "e6rm", "hsrm", "p2rm", "uyrm", "zqrm",
    "a5rn", "a7rn", "bfrn", "hxrm", "6crm", "7irm", "burn",
)
