"""The five early Richmat remote apps: one engine, one key table, five name rules.

AppRMControl 18.2.5, Bailey's Bed Control 2.1.2, INNOVA 1.0.0, LP 2.0.0 and
W.Silver Products 1.1.0 pick a remote layout from the first four characters of the
Bluetooth name. Every layout is a set of keys, and each key is a bare character
on one kind of bed and a ``6E 01`` frame on the other. The keys are in
``richmat_early_data.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from types import MappingProxyType
from typing import Final

from ..beds.catalog_buttons import Kind
from ..codec import richmat as codec
from ..execution import STREAM_HOLD
from .richmat import RichmatProfile
from .richmat_early_data import ROWS, Tokens

TICK_MS: Final = 100
"""The send thread's sleep: held keys repeat and a tap is released one pass later."""
HELLO: Final = codec.frame(codec.BED, 0x02, 0x01, 0x00)
HELLO_SETTLE_MS: Final = 500
PREFIX: Final = codec.encode("nordic", ord("m"))
"""BERM and THRM send ``m`` once before each press."""
PREFIXED_LAYOUTS: Final = frozenset({"BERM", "THRM"})
ALARM_QUERY: Final = codec.frame(codec.BED, 0x08, 0x01, 0x01)
ALARM_REPLY: Final = codec.frame(codec.BED, 0x09, 0x01, 0x00)
ALARM_REPLY_TIMEOUT_MS: Final = 5000
ALARM_SPACING_MS: Final = 50
ALARM_MAX_MINUTES: Final = 1439


@dataclass(frozen=True, slots=True)
class EarlyApp:
    """What one app does differently from its sisters."""

    name: str
    # The letter that marks this app's rows in the key table.
    letter: str
    # The first two apps only know bare characters: no frames, replies or alarm.
    framed: bool = True
    # Writes of one recall or save.
    burst: int = 1
    # Writes of one recall on a framed bed, which sends no release after it.
    framed_recalls: int = 1
    # Name prefixes that open another layout, and names that open a chooser.
    aliases: Mapping[str, str] = MappingProxyType({})
    pickers: Mapping[str, tuple[str, ...]] = MappingProxyType({})
    # Layouts with an alarm in the bed. Its presets are the ones the app offers.
    alarm_layouts: frozenset[str] = frozenset()


_PICKERS: Final = MappingProxyType(
    {"ZRS0": ("B8TT", "B9TT"), "ZRS1": ("ZRI0", "I4RM", "I5RM"), "ZRS2": ("ZR00", "ZR01")}
)
_ALIASES: Final = MappingProxyType({"ZR12": "UMRM", "ZR90": "S9RM"})
_ALARM_PRESETS: Final[dict[str, tuple[str, ...]]] = {
    "I3RM": ("tv", "zero_g", "anti_snore"),
    "IGRM": ("anti_snore", "tv"),
    "M3RM": ("tv",),
    "O1RM": ("tv", "anti_snore"),
    "O4RM": ("tv", "anti_snore"),
    "U2RM": ("tv",),
    "U4RM": ("anti_snore", "tv"),
    "ULRM": ("anti_snore",),
    "V2RM": ("tv",),
    "V4RM": ("zero_g", "tv", "anti_snore"),
    "W2RM": ("tv",),
    "X1RM": ("zero_g", "anti_snore"),
    "Y3RM": ("tv",),
    "ZR10": ("zero_g", "tv"),
    "ZR50": ("anti_snore", "tv"),
}
_ALARM_MASSAGE: Final = {"V4RM": 0x5D}
"""V4RM's hidden key: only the alarm uses it, as the choice of massage."""
_FIRST_ALARMS: Final = frozenset({"I3RM", "U4RM", "V4RM", "X1RM", "ZR10", "ZR50"})

APPS: Final[Mapping[str, EarlyApp]] = MappingProxyType(
    {
        "apprmcontrol": EarlyApp(
            "RMControl (18.2.5)", "A", framed_recalls=2, pickers=_PICKERS,
            alarm_layouts=_FIRST_ALARMS,
        ),
        "baileys": EarlyApp(
            "Bailey's Bed Control (older)", "B", aliases=_ALIASES, pickers=_PICKERS,
            alarm_layouts=_FIRST_ALARMS | {"IGRM"},
        ),
        "appinnova": EarlyApp("INNOVA (Richmat)", "I", framed=False, burst=3),
        "lp": EarlyApp("LP Adjustable Base (2.0)", "L", framed=False, burst=3),
        "w_silver": EarlyApp(
            "W.Silver Products (1.1)", "W", aliases=_ALIASES, pickers=_PICKERS,
            alarm_layouts=frozenset(_ALARM_PRESETS),
        ),
    }
)
# The app rows' own labels; the other classic apps are "<name> app".
ROW_LABELS: Final = {
    "apprmcontrol": "RMControl app (18.2.5)",
    "baileys": "Bailey's Bed Control app (older)",
    "appinnova": "INNOVA app (Richmat)",
    "lp": "LP Adjustable Base app (2.0)",
    "w_silver": "W.Silver Products app (1.1)",
}

PROFILE: Final = RichmatProfile(
    key="richmat_early",
    execution=STREAM_HOLD,
    # The app takes a service and its characteristics by position, not by UUID.
    transports=(),
    motor_repeat_ms=TICK_MS,
)

# Motors by table key, with the cover name each has. ``motor_N`` keeps a number
# where the app's pictures contradict each other or name no body part.
AXES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "back": "back",
        "legs": "legs",
        "back_legs": "back_legs",
        # BERM and I5RM draw head and back on one pair and the back alone on another.
        "head_back": "head_back",
        "head": "head",
        "head_left": "head_left",
        "head_right": "head_right",
        "pillow": "pillow",
        "headrest": "headrest",
        "lumbar": "lumbar",
        "lumbar_in_out": "lumbar_in_out",
        "tilt": "tilt",
        "seat": "seat",
        "thighs": "thighs",
        "lower_legs": "lower_legs",
        "motor_1": "motor_1",
        "motor_3": "motor_3",
        "motor_4": "motor_4",
        "motor_5": "motor_5",
        "auxiliary": "auxiliary",
        "zero_gravity_motor": "zero_gravity",
        "bed_height": "bed_height",
        "bed_tilt": "bed_tilt",
        "head_end_tilt": "head_end_tilt",
        "foot_end_tilt": "foot_end_tilt",
    }
)
MEMORIES: Final = ("memory_1", "memory_2", "memory_3")
# Presets every bed names the same way, then the ones with their own button.
STANDARD_PRESETS: Final[Mapping[str, str]] = MappingProxyType(
    {"flat": "flat", "zero_g": "zero gravity", "anti_snore": "anti-snore", "tv": "TV", "lounge": "lounge"}
)
NAMED_PRESETS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "flat_2": "Second flat position",
        "position_1": "Position 1",
        "position_2": "Position 2",
        "position_3": "Position 3",
        "relax": "Relax position",
        "tilt_position": "Tilt position",
        "head_lumbar": "Head and lumbar position",
    }
)
PRESETS: Final = frozenset({*STANDARD_PRESETS, *NAMED_PRESETS, *MEMORIES})
BUTTONS: Final[Mapping[str, tuple[str, Kind]]] = MappingProxyType(
    {
        "head_massage": ("Head massage", Kind.MASSAGE),
        "foot_massage": ("Foot massage", Kind.MASSAGE),
        "head_toggle": ("Head massage on/off", Kind.MASSAGE),
        "foot_toggle": ("Foot massage on/off", Kind.MASSAGE),
        "head_massage_up": ("Head massage up", Kind.MASSAGE),
        "head_massage_down": ("Head massage down", Kind.MASSAGE),
        "foot_massage_up": ("Foot massage up", Kind.MASSAGE),
        "foot_massage_down": ("Foot massage down", Kind.MASSAGE),
        "intensity_up": ("Massage intensity up", Kind.MASSAGE),
        "intensity_down": ("Massage intensity down", Kind.MASSAGE),
        # B8RM's + and - send codes that mean something else on its sister remotes.
        "massage_plus": ("Massage plus", Kind.MASSAGE),
        "massage_minus": ("Massage minus", Kind.MASSAGE),
        "speed_up": ("Massage speed up", Kind.MASSAGE),
        "speed_down": ("Massage speed down", Kind.MASSAGE),
        "massage_mode": ("Massage mode", Kind.MASSAGE),
        "wave": ("Massage wave", Kind.MASSAGE),
        "pulse": ("Pulse massage", Kind.MASSAGE),
        "constant": ("Constant massage", Kind.MASSAGE),
        "massage_low": ("Low massage", Kind.MASSAGE),
        "massage_medium": ("Medium massage", Kind.MASSAGE),
        "massage_high": ("High massage", Kind.MASSAGE),
        "massage_toggle": ("Massage on/off", Kind.MASSAGE),
        "massage_off": ("Massage off", Kind.MASSAGE),
        "timer_all_on": ("Massage timer / all on", Kind.MASSAGE),
        "timer_all_off": ("Massage timer / all off", Kind.MASSAGE),
    }
)
"""Keys that are one tap. ``light``, ``light_off``, ``set``, ``p_key``, ``reset`` and the
``timer_<minutes>`` keys have shapes of their own."""


@dataclass(frozen=True, slots=True)
class Key:
    """One key: its bare character, and its framed code when it has one."""

    raw: int
    framed: int | None
    held: bool = False
    writes: int = 1

    def on(self, *, nordic: bool) -> Command | None:
        """The command this key sends on one kind of bed, or None when it has none there."""
        code = self.raw if nordic else self.framed
        return None if code is None else Command(code, self.held, self.writes)


@dataclass(frozen=True, slots=True)
class Command:
    code: int
    held: bool = False
    writes: int = 1


@dataclass(frozen=True, slots=True)
class Preset:
    recall: Command
    save: Command | None
    # A key the app recalls on release and saves on a long press.
    long_press: bool


@dataclass(frozen=True, slots=True)
class Remote:
    """The keys one layout offers on one kind of bed."""

    # A motor with only a raise key has no lower command.
    axes: Mapping[str, tuple[int, int | None]]
    presets: Mapping[str, Preset]
    buttons: Mapping[str, Command]
    timers: Mapping[int, int]
    prefixed: bool

    def __bool__(self) -> bool:
        return bool(self.axes or self.presets or self.buttons)


def _key(token: str) -> Key:
    held, triple = token[1:] == "*" or token[5:] == "*", token[1:] == "x" or token[5:] == "x"
    digits = token[1:5] if len(token) >= 5 else ""
    return Key(ord(token[0]), int(digits, 16) if digits else None, held, 3 if triple else 1)


@cache
def layouts(app: str) -> Mapping[str, Mapping[str, Tokens]]:
    """Each layout's keys as one app stores them."""
    letter = APPS[app].letter
    return MappingProxyType(
        {
            layout: tokens
            for letters, codes, tokens in ROWS
            if letter in letters
            for layout in codes.split()
        }
    )


def layouts_for_name(app: str, name: str | None) -> tuple[str, ...]:
    """The layouts an app opens for a Bluetooth name: none, one, or its chooser's."""
    if not name:
        return ()
    prefix, profile = name[:4].upper(), APPS[app]
    prefix = profile.aliases.get(prefix, prefix)
    return profile.pickers.get(prefix, (prefix,) if prefix in layouts(app) else ())


@cache
def remote(app: str, layout: str, *, nordic: bool) -> Remote:
    """The layout's keys that reach a bed taking bare characters (``nordic``) or frames."""
    axes: dict[str, tuple[int, int | None]] = {}
    presets: dict[str, Preset] = {}
    buttons: dict[str, Command] = {}
    timers: dict[int, int] = {}
    for name, tokens in layouts(app)[layout].items():
        first, second = (tokens, None) if isinstance(tokens, str) else tokens
        command = _key(first).on(nordic=nordic)
        if command is None:
            continue
        other = _key(second).on(nordic=nordic) if second else None
        if name in AXES:
            if other is not None or second == "":
                axes[name] = (command.code, other.code if other is not None else None)
        elif name in PRESETS:
            presets[name] = Preset(command, other, second is not None)
        elif name.startswith("timer_") and name.removeprefix("timer_").isdigit():
            timers[int(name.removeprefix("timer_"))] = command.code
        else:
            buttons[name] = command
    return Remote(axes, presets, buttons, timers, layout in PREFIXED_LAYOUTS)


def alarm_actions(app: str, layout: str) -> dict[str, int]:
    """The alarm choices of a layout, by preset, with the code each arms."""
    if layout not in APPS[app].alarm_layouts:
        return {}
    presets = remote(app, layout, nordic=False).presets
    actions = {name: presets[name].recall.code for name in _ALARM_PRESETS[layout]}
    if (massage := _ALARM_MASSAGE.get(layout)) is not None:
        actions["massage"] = massage
    return actions
