"""The MotoSleep and Power Bob apps as profiles over ``codec/motomotion.py``.

Bed names have 14 characters. Both apps come from one code base and read the
same positions of an HHC name: 8 and 9 are the model, 10 to 13 its options.
MotoSleep (5.0.6 to 5.1.7) knows every model of Power Bob (2.0.3) and more, with
the same keys, so its tables decide the panel. The profile key says how a bed is
driven: ``power_bob`` for the models Power Bob knows, ``motosleep`` for the
others, for names that want wrapped keys and for binary MOTO names. ``legacy``
keeps manual entries without a usable name on two axes. Never infer capabilities
from another HHC model.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import ClassVar, Final, Literal

from ..codec.motomotion import decimal_fields
from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities

Command = str | int
MotorPair = tuple[Command, Command]
StopAction = Command | tuple[int, int]
ProfileKey = Literal["power_bob", "motosleep", "legacy"]

NAME_LENGTH: Final = 14

# Power Bob's Settings light page. RGB channels are scaled to 0..120; the motion
# sensor timer takes 0..540 seconds, 0 being Off. The app writes $z before a
# setting: 20 ms before each colour channel (100 ms in MotoSleep), 50 ms before
# the timer or alarm.
RGB_REGISTERS: Final = (315, 316, 317)
MOTION_TIMER_REGISTER: Final = 319
MOTION_TIMER_MAX_SECONDS: Final = 540
RGB_STEP_MS: Final = 20
# It waits as long after the ``$z`` it sends before each channel on unwrapped names.
MOTOSLEEP_RGB_STEP_MS: Final = 100
SETTING_DELAY_MS: Final = 50
# Names with an uppercase E at index 11 add the alarm and set the clock 500 ms
# after the receiver is found. Alarm strength 0 (Off), 1 or 2 selects its code.
CLOCK_DELAY_MS: Final = 500
ALARM_CODES: Final = ("0017", "0118", "0219")
# Status reports by token count: the R, G, B and timer tokens. 75-token reports
# also carry the alarm hour, minute and strength.
STATUS_LIGHT_TOKENS: Final[Mapping[int, tuple[int, int, int, int]]] = MappingProxyType(
    {39: (18, 19, 20, 30), 71: (18, 19, 20, 30), 75: (28, 29, 30, 54)}
)
STATUS_ALARM_TOKENS: Final = (8, 9, 11)
# A status report runs from `$` to CR.
REPORT_START: Final = b"$"
REPORT_END: Final = b"\r"


def clock_frame(now: datetime) -> bytes:
    """The local time as unpadded hour, minute and second, then 1100."""
    return decimal_fields(f"{now.hour}{now.minute}{now.second}", "1100", record_type="A")


def alarm_frame(hour: int, minute: int, strength: int) -> bytes:
    """The alarm time as HHMM00, then the strength code."""
    return decimal_fields(f"{hour:02d}{minute:02d}00", ALARM_CODES[strength])


def reported_rgb(red: int, green: int, blue: int) -> tuple[int, int, int]:
    """A reported 0..120 channel as the app's 0..255 colour."""
    return (min(255, int(red * 2.125)), min(255, int(green * 2.125)), min(255, int(blue * 2.125)))


class MotoSleepTransport(StrEnum):
    """Frame forms: raw letters, letters raw or wrapped by name, binary words."""

    POWER_BOB_ASCII = "power_bob_ascii"
    HHC_ASCII = "hhc_ascii"
    MOTO_BINARY = "moto_binary"


@dataclass(frozen=True, slots=True)
class MotoSleepProfile:
    """One app's controls for one advertised-name branch (``profile_id``)."""

    # No hold: movement repeats the configured pulses.
    execution: ClassVar[ExecutionCapabilities] = NO_EXECUTION_CAPABILITIES

    key: ProfileKey
    profile_id: str
    transport: MotoSleepTransport
    motors: Mapping[str, MotorPair]
    presets: Mapping[str, Command]
    # The app's name for a motor that was released under a neutral key.
    motor_labels: Mapping[str, str] = MappingProxyType({})
    # Motors that were released on this model although the app does not draw them.
    spare_motors: Mapping[str, MotorPair] = MappingProxyType({})
    memory_recall: tuple[Command, ...] = ()
    memory_save: tuple[Command, ...] = ()
    light_toggle: Command | None = None
    rgb_light: bool = False
    rgb_step_ms: int = RGB_STEP_MS
    motion_timer: bool = False
    alarm: bool = False
    massage: Mapping[str, Command] = MappingProxyType({})
    stop: tuple[StopAction, int, int] | None = None
    write_with_response: bool = True
    wrapped: bool = False
    swing: Command | None = None
    synchro: tuple[int, int] | None = None
    auxiliary_action: Command | None = None


def _frozen(mapping: Mapping[str, Command | MotorPair] | None = None) -> Mapping:
    return MappingProxyType(dict(mapping or {}))


def _profile(
    app: ProfileKey,
    profile_id: str,
    transport: MotoSleepTransport,
    *,
    motors: Mapping[str, MotorPair],
    commands: str = "",
    rgb_light: bool = False,
    wrapped: bool = False,
) -> MotoSleepProfile:
    """Build an ASCII profile from its APK-reachable literal inventory."""
    available = set(commands)
    presets = {
        key: command
        for key, command in {
            "flat": "O",
            "anti_snore": "R",
            "tv": "S",
            "zero_g": "T",
        }.items()
        if command in available
    }
    recall = tuple(command for command in ("U", "V") if command in available)
    save = tuple(command for command in ("Z", "a") if command in available)
    massage = {
        key: command
        for key, command in {
            # Standard panels use C/B while PanelZero uses J/I for the same
            # head/foot on-off actions. The variants are mutually exclusive.
            "head_toggle": "C" if "C" in available else "J",
            "foot_toggle": "B" if "B" in available else "I",
            "off": "D",
            "head_up": "G",
            "head_down": "H",
            "foot_up": "E",
            "foot_down": "F",
        }.items()
        if command in available
    }
    return MotoSleepProfile(
        key=app,
        profile_id=profile_id,
        transport=transport,
        motors=_frozen(motors),
        presets=_frozen(presets),
        memory_recall=recall,
        memory_save=save,
        light_toggle="A" if "A" in available else None,
        rgb_light=rgb_light,
        massage=_frozen(massage),
        stop=("b", 5, 30),
        write_with_response=transport is not MotoSleepTransport.POWER_BOB_ASCII,
        wrapped=wrapped,
        auxiliary_action="W" if "W" in available else None,
    )


# The keys of each section the apps draw. They call Back "Head" and Legs "Foot".
_HEAD_KEYS: Final[MotorPair] = ("K", "L")
_FOOT_KEYS: Final[MotorPair] = ("M", "N")
_UPPER_KEYS: Final[MotorPair] = ("P", "Q")
_LOWER_KEYS: Final[MotorPair] = ("p", "q")
_SECTION_KEYS: Final[Mapping[str, MotorPair]] = MappingProxyType(
    {
        "back": _HEAD_KEYS,
        "legs": _FOOT_KEYS,
        "neck": _UPPER_KEYS,
        "lumbar": _LOWER_KEYS,
        "tilt": _UPPER_KEYS,
        "head_feet": _LOWER_KEYS,  # Panel Zero's third pair moves both.
    }
)
# Characters 8 and 9, or character 8 alone, to the sections the panel draws
# besides Back. The apps' own model list confirms the motor counts.
_MODEL_SECTIONS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "0": ("legs", "head_feet", "tilt"),
        "1": ("neck", "legs"),
        "11": (),
        "12": ("legs",),
        "15": ("legs", "lumbar"),
        "16": ("legs", "tilt"),
        "21": (),
        "23": ("neck", "legs"),
        "25": ("lumbar", "legs"),
        "31": (),
        "33": ("neck", "legs"),
        "34": ("neck", "lumbar", "legs"),
        "35": ("legs", "neck"),
        "36": ("legs", "tilt"),
        "41": (),
        "43": ("neck", "legs"),
        "44": ("neck", "lumbar", "legs"),
        "45": ("legs", "lumbar"),
        "46": ("legs", "tilt"),
        "5": (),
        "55": ("neck", "legs", "tilt"),
        "65": ("lumbar", "legs"),
        "75": ("neck", "lumbar", "legs"),
        "85": ("legs", "tilt"),
        "95": ("legs", "tilt"),
        "97": ("neck", "lumbar", "legs"),
        "98": ("lumbar", "legs"),
        "A": ("legs", "lumbar"),
        "C": ("legs", "neck"),
        "E": (),
        "G": ("legs", "lumbar"),
        "H": ("legs", "tilt"),
        "I": (),
    }
)
# Where a model's motor is on the other pair of keys. Panels A15 and D345 choose
# the pair by name instead.
_MODEL_KEYS: Final[Mapping[tuple[str, str], MotorPair]] = MappingProxyType(
    {
        ("25", "lumbar"): _UPPER_KEYS,
        ("55", "tilt"): _LOWER_KEYS,
        ("65", "lumbar"): _UPPER_KEYS,
        ("H", "tilt"): _LOWER_KEYS,
    }
)
# Each panel's other buttons. Where the apps differ, a button of either counts.
_PANEL_COMMANDS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "zero": "aAEFGHIJOUVZ",
        "one": "O",
        "two": "aABCDOUVZ",
        "three": "aAORSTUVZ",
        "four": "aABCDORSTUVZ",
        "five": "O",
        "five_new": "O",
        "six": "O",
        "six_new": "OT",
        "seven": "aABCDOUVZ",
        "eight": "aAORSTUVZ",
        "nine": "O",
        "wr1140": "aABCDORSTUVZ",
        "a15": "aAORSTUVZ",
        "d345": "aABCDOUVZ",
        "six_zg": "T",
        "e": "AORW",
        "f": "aABCDORSTUVZ",
        "g": "aABCDORSTUVZ",
        "h": "aABCDORSTUVZ",
        "i": "",
        "j": "",
    }
)
# Models that Power Bob draws on another panel (Three and Four) keep its buttons too.
_MODEL_COMMANDS: Final[Mapping[str, str]] = MappingProxyType(
    {"36": "aABCDORSTUVZ", "46": "aABCDORSTUVZ"}
)
_SYNCHRO_PANELS: Final = frozenset({"f", "g", "h", "wr1140", "five_new", "six_new"})
_POWER_BOB_MODELS: Final = frozenset("0123456789ABCD")
# Single-colour lights on Power Bob's Mood page: PanelEight (issue #470), PanelSeven
# (issue #973) and PanelA15 (Motomotion CB18B-CH13C, HHC4197815CDEF, PR #1318).
_TOGGLE_LIGHT_PANELS: Final = frozenset({"seven", "eight", "a15"})


def _hhc_panel(model: str, option: str) -> str:
    """The panel for characters 8 and 9. "I" as character 13 picks a newer drawing."""
    first = model[0]
    if first in "EFGHIJ":
        return first.lower()
    if model == "15" or first == "A":
        return "a15"
    if model in ("35", "36", "45", "85") or first == "C":
        return "d345"
    if model == "46":
        return "one"
    if first in "4B" or model in ("25", "55"):
        return "four"
    if model in ("95", "96", "97", "98"):
        return "wr1140"
    if first == "3" or model in ("65", "75"):
        return "three"
    if first in "56" and option == "I":
        return "five_new" if first == "5" else "six_new"
    return {
        "0": "zero",
        "2": "two",
        "5": "five",
        "6": "six",
        "7": "seven",
        "8": "eight",
        "9": "nine",
        "D": "six_zg",
    }.get(first, "one")


def _hhc_motors(panel: str, model: str, options: str) -> dict[str, MotorPair]:
    """The sections a panel draws, each with the pair of keys it repeats."""
    if panel == "j":  # Three bars with binary commands and no label.
        return {}
    if panel == "one":  # Also the panel of every unknown model.
        row = {"1": "11", "2": "12", "6": "16"}.get(model[1], "1")
    else:
        row = model if model in _MODEL_SECTIONS else model[0]
    motors = {"back": _HEAD_KEYS}
    for section in _MODEL_SECTIONS.get(row, ("legs",)):
        motors[section] = _MODEL_KEYS.get((row, section), _SECTION_KEYS[section])
    if panel in ("a15", "d345"):
        lower = "H" in (options[3:] if panel == "a15" else options[2:])
        motors[_third_motor(motors)] = _LOWER_KEYS if lower else _UPPER_KEYS
    return motors


def _third_motor(motors: Mapping[str, MotorPair]) -> str:
    return next(section for section in motors if section not in ("back", "legs"))


def _released_motors(
    panel: str, model: str, sections: Mapping[str, MotorPair]
) -> dict[str, MotorPair]:
    """The motors earlier versions offered on a model, besides Back.

    Their keys are entity and action identities, so a section that was released
    under a neutral key keeps it and only gets the app's name.
    """
    if model[0] not in _POWER_BOB_MODELS:
        return {}
    if panel == "d345" and model != "36":
        return {"legs": _FOOT_KEYS, "auxiliary": sections[_third_motor(sections)]}
    released = {} if panel in ("one", "five", "five_new") else {"legs": _FOOT_KEYS}
    if panel == "zero":
        released["lumbar"] = _LOWER_KEYS
    elif panel == "wr1140":
        released |= {"lumbar": _LOWER_KEYS, "auxiliary": _UPPER_KEYS}
    elif panel in ("two", "four") or model == "46":
        released |= {"auxiliary_1": _LOWER_KEYS, "auxiliary_2": _UPPER_KEYS}
    return released


def _resolve_hhc(name: str) -> MotoSleepProfile:
    model, options = name[8:10].upper(), name[10:14].upper()
    panel = _hhc_panel(model, options[3])
    commands = _MODEL_COMMANDS.get(model, _PANEL_COMMANDS[panel])
    if panel == "seven" and options[3] == "Z":
        commands += "T"
    if model == "36":  # Released without massage; "H" hides the row or its foot key.
        hidden = "BCD" if options[3] == "H" else "B" if options[2] == "H" else ""
        commands = "".join(command for command in commands if command not in hidden)
    sections = _hhc_motors(panel, model, options)
    released = _released_motors(panel, model, sections)
    key_of = {keys: key for key, keys in released.items()}
    motors = {key_of.get(keys, section): keys for section, keys in sections.items()}
    wrapped = options[1] == "M"
    power_bob = not wrapped and model[0] in _POWER_BOB_MODELS
    profile = _profile(
        "power_bob" if power_bob else "motosleep",
        f"power_bob_{panel}" if power_bob else f"motosleep_hhc_{panel}",
        MotoSleepTransport.POWER_BOB_ASCII if power_bob else MotoSleepTransport.HHC_ASCII,
        motors=motors,
        commands=commands,
        # Power Bob's Settings has one light page whatever the model: Night (motion
        # sensor timer only) for an uppercase D, otherwise Mood (colour and timer).
        # MotoSleep has it the other way round: its light page has the colour wheel
        # for a D. Its other names keep the colour light earlier releases gave them.
        rgb_light=panel not in _TOGGLE_LIGHT_PANELS if name[10] != "D" else not power_bob,
        wrapped=wrapped,
    )
    return replace(
        profile,
        rgb_step_ms=RGB_STEP_MS if power_bob else MOTOSLEEP_RGB_STEP_MS,
        motor_labels=_frozen(dict(zip(motors, sections, strict=True))),
        spare_motors=_frozen({k: keys for k, keys in released.items() if k not in motors}),
        stop=None if panel == "j" else profile.stop,
        motion_timer=True,
        alarm=name[11] == "E",
        # MainPanel sends 00012 when the current bind state is false and 00015 when
        # it is true.  Store desired-state opcodes as (enable, disable).
        synchro=(12, 15) if not power_bob and panel in _SYNCHRO_PANELS else None,
    )


_MOTO_RE = re.compile(r"^MOTO(B|S)(\d{2})(\w)([0-9])([BCD])([A-Za-f])(\w)(\w)(\w)")

# Name index 7 -> page, and its motors from the page's BarButton instances.
_MOTO_MOTORS: dict[str, tuple[str, dict[str, MotorPair]]] = {
    "0": (
        "wrs23ms",
        {
            "back": (0x0002, 0x0001),
            "legs": (0x0200, 0x0100),
            "head": (0x0020, 0x0010),
            "lumbar": (0x0080, 0x0040),
            "feet": (0x0008, 0x0004),
        },
    ),
    "1": (
        "wrs14dmm",
        {"back": (0x0020, 0x0010), "legs": (0x0200, 0x0100), "head": (0x0002, 0x0001)},
    ),
    "2": (
        "wrs18ms",
        {
            "back": (0x0002, 0x0001),
            "legs": (0x0200, 0x0100),
            "lumbar": (0x0080, 0x0040),
            "feet": (0x0008, 0x0004),
        },
    ),
    "3": (
        "wrs14ms",
        {"back": (0x0002, 0x0001), "legs": (0x0200, 0x0100), "feet": (0x0008, 0x0004)},
    ),
    "4": (
        "wrs20ms",
        {
            "back": (0x0002, 0x0001),
            "legs": (0x0200, 0x0100),
            "head": (0x0020, 0x0010),
            "lumbar": (0x0080, 0x0040),
            "feet": (0x0008, 0x0004),
        },
    ),
    "5": (
        "wrs16ms",
        {"back": (0x0002, 0x0001), "legs": (0x0200, 0x0100), "feet": (0x0008, 0x0004)},
    ),
    "6": (
        "wrc30mms",
        {
            "neck": (0x0020, 0x0010),
            "back": (0x0002, 0x0001),
            "lumbar": (0x0080, 0x0040),
            "legs": (0x0008, 0x0004),
        },
    ),
    "7": (
        "wrs27ms",
        {"back": (0x000A, 0x0005), "legs": (0x00A0, 0x0050), "lumbar": (0x0200, 0x0100)},
    ),
    "8": (
        "wrs20ms_swing",
        {
            "back": (0x0002, 0x0001),
            "legs": (0x0200, 0x0100),
            "head": (0x0020, 0x0010),
            "lumbar": (0x0080, 0x0040),
            "feet": (0x0008, 0x0004),
        },
    ),
    "9": (
        "wr219",
        {"back": (0x000A, 0x0005), "lumbar": (0x0200, 0x0100), "legs": (0x00A0, 0x0050)},
    ),
}


def _moto_page(page: str) -> MotoSleepProfile:
    name, motors = _MOTO_MOTORS[page]
    presets: dict[str, Command]
    swing: Command | None = None
    if page == "9":
        presets = {"flat": 0x5555, "anti_snore": 0x8009, "zero_g": 0x800B}
        swing = 0x9089
    else:
        presets = {"flat": 0x800E, "anti_snore": 0x8009, "tv": 0x800A, "zero_g": 0x800B}
        if page == "8":
            swing = 0x8014
    slots = {"8": 1, "9": 0}.get(page, 2)  # Swing takes the place of memory 2.

    return MotoSleepProfile(
        key="motosleep",
        profile_id=f"motosleep_moto_{name}",
        transport=MotoSleepTransport.MOTO_BINARY,
        motors=_frozen(motors),
        presets=_frozen(presets),
        memory_recall=(0x800C, 0x800D)[:slots],
        memory_save=(0x811D, 0x811E)[:slots],
        # The app's remaining model flags select runtime massage/audio tables.
        # Do not infer bed capabilities or friendly labels without those tables.
        stop=((0x9088, 1), 6, 100) if page == "9" else ((0x0000, 0), 5, 100),
        write_with_response=True,
        swing=swing,
    )


MOTO_PAGES: Final[Mapping[str, MotoSleepProfile]] = MappingProxyType(
    {page: _moto_page(page) for page in _MOTO_MOTORS}
)
# A binary transport with no speculative bed controls.
MOTO_UNKNOWN: Final = MotoSleepProfile(
    key="motosleep",
    profile_id="motosleep_moto_unknown",
    transport=MotoSleepTransport.MOTO_BINARY,
    motors=_frozen(),
    presets=_frozen(),
)
# Manual configurations created before model routing had no reliable local
# name. Keep their prior two-axis behavior, but do not expose speculative
# auxiliary, massage, light, memory, or sync entities.
LEGACY: Final = _profile(
    "legacy",
    "motosleep_unknown",
    MotoSleepTransport.HHC_ASCII,
    motors={"back": ("K", "L"), "legs": ("M", "N")},
    commands="O",
    wrapped=True,
)


def _resolve_moto(name: str) -> MotoSleepProfile:
    if _MOTO_RE.match(name) is None or len(name) != NAME_LENGTH:
        return MOTO_UNKNOWN
    return MOTO_PAGES.get(name[7], MOTO_UNKNOWN)


def resolve_motosleep_profile(device_name: str | None) -> MotoSleepProfile:
    """Resolve the exact OEM-app profile selected by an advertised local name."""
    name = (device_name or "").rstrip("\0")  # Some receivers pad it to 16 bytes.
    upper_name = name.upper()
    if upper_name.startswith("MOTO"):
        return _resolve_moto(upper_name)
    if "HHC" in upper_name and len(name) >= NAME_LENGTH:
        return _resolve_hhc(name)
    return LEGACY
