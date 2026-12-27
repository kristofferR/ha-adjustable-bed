"""Readable entity labels for app-catalogued Richmat-family actions.

Several apps (HJBed, Casper/Hush Base, Good Vibe, Richmat app) name their
actions after one shared enum vocabulary such as
``deviceFunctionItemMassageHeadInstensityStrengthen``, and others ship screen
labels with line breaks and shouting capitals. These helpers turn both into
sentence-case names a person recognises. They only change display text: entity
keys and unique IDs are derived elsewhere and stay stable.
"""

from __future__ import annotations

import re
from typing import Final

from ..catalog_buttons import MUSIC_KEYS, Kind, classify

_PREFIXES: Final = ("deviceFunctionItem", "deviceFunctionSofa", "deviceFunction")

# Whole names whose literal reading would mislead.
_NAMES: Final[dict[str, str]] = {
    "None": "No action",
    "Mlily Menu": "Menu",
    "Title Fan": "Fan menu",
    "Title Massage": "Massage menu",
    "Title Massage Japan": "Japanese massage menu",
    "Title Massage Russian": "Russian massage menu",
    "Title Timer": "Timer menu",
    "Send Start Detection": "Start detection",
    "Send Stop Detection": "Stop detection",
    "Forward": "Sofa forward",
    "Backward": "Sofa backward",
    # The apps draw "Factory Reset" on both controls.
    "Relieve Zero Gravity Setting": "Factory reset",
    "Relieve Snore Setting": "Factory reset",
}

# Misspellings and literal translations in the shared vocabulary.
_PHRASES: Final[tuple[tuple[str, str], ...]] = (
    ("Lumber", "Lumbar"),
    ("Anti Snoring", "Anti-snore"),
    ("Instensity", "Intensity"),
    ("Instens", "Intensity"),
    ("Volumu", "Volume"),
    ("Pressur ", "Pressure "),
    ("Forword", "Forward"),
    ("Tile ", "Tilt "),
    ("Blue Tooth", "Bluetooth"),
    ("T V", "TV"),
    ("Un Wind", "Unwind"),
    ("Release Pressure Position", "Pressure relief position"),
    ("Intensity Strengthen", "Intensity up"),
    ("Intensity Weaken", "Intensity down"),
    ("Speed Strengthen", "Speed up"),
    ("Speed Weaken", "Speed down"),
    ("Coaxing Sleep Mode", "Sleep aid"),
    ("Help Sleep Mode", "Sleep aid"),
    ("Swing Help Sleep", "Swing sleep aid"),
    ("Help Get Up", "Get-up assist"),
    ("Music Shake Close", "Music massage off"),
    ("Music Shake", "Music massage"),
    ("First Gear", "Level 1"),
    ("Second Gear", "Level 2"),
    ("Third Gear", "Level 3"),
    ("High Gear", "High"),
    ("Middle Gear", "Medium"),
    ("Low Gear", "Low"),
    ("First Mode", "Mode 1"),
    ("Second Mode", "Mode 2"),
    ("Third Mode", "Mode 3"),
    ("Open Or Close", "On/off"),
    ("Light Close", "Light off"),
    ("Music Close", "Music off"),
    ("Vibration Close", "Vibration off"),
    ("Switch Sound Track", "Switch soundtrack"),
)

_KEEP_UPPER: Final = frozenset({"TV", "USB", "UBL", "LED", "RGB", "AI", "PIN", "ID"})
_PROPER: Final = frozenset({"Bluetooth"})
_SLOT: Final = re.compile(r"^[A-Z]\d+$")


def _sentence(words: list[str]) -> str:
    out = []
    for index, word in enumerate(words):
        if word.upper() in _KEEP_UPPER and word.isupper() or _SLOT.match(word) or word in _PROPER:
            out.append(word)
        elif index == 0:
            out.append(word[:1].upper() + word[1:].lower())
        else:
            out.append(word.lower())
    return " ".join(out)


# The app's speaker enums, by the key code each sends.
_MUSIC_ENUMS: Final[dict[str, str]] = {
    enum: MUSIC_KEYS[code]
    for enum, code in (
        ("AdjustVolume", 0xB7),
        ("MusicCut", 0xB8),
        ("MusicClose", 0xB9),
        ("MusicSwitchSoundTrack", 0xC4),
        ("MusicPreviousSong", 0xD2),
        ("MusicNextSong", 0xD3),
        ("MusicVolumuUp", 0xD4),
        ("MusicVolumuDown", 0xD5),
        ("MusicShakeMode", 0xD6),
        ("MusicPausePlay", 0xD7),
        ("MusicBlueToothSwitch", 0xD8),
    )
}


# On remotes where these two keys change how the held keys work, the apps draw
# "Press & Release" and "Press & Hold" on them.
PRESS_SETTING: Final[dict[str, str]] = {
    "deviceFunctionItemHeadUpAndFootDown": "Press and release",
    "deviceFunctionItemFootUpAndHeadDown": "Press and hold",
}


def function_label(enum: str) -> str:
    """Name a ``deviceFunction*`` action the way a person would."""
    for prefix in _PREFIXES:
        if enum.startswith(prefix):
            enum = enum.removeprefix(prefix)
            break
    if (music := _MUSIC_ENUMS.get(enum)) is not None:
        return music
    text = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[0-9])(?=[A-Za-z])", " ", enum)
    text = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", text).strip()
    if text in _NAMES:
        return _NAMES[text]
    text += " "
    for old, new in _PHRASES:
        text = text.replace(old, new)
    text = re.sub(r"\b(\d+) Min\b", r"\1 minutes", text)
    text = re.sub(r"\b(\d+) Hour\b", r"\1 hours", text)
    text = text.strip()
    if text in _NAMES:
        return _NAMES[text]
    words = text.split()
    # "Bed Light Switch" toggles: say so.
    if words and words[-1] == "Switch":
        words[-1] = "on/off"
    return _sentence(words)


_SCREEN: Final[dict[str, str]] = {
    "ZG": "Zero G",
    "POS1": "Position 1",
    "POS2": "Position 2",
    "POS3": "Position 3",
}


# The enum's long-press operands: each stores the current position in its preset.
_PRESET_SAVES: Final = frozenset({
    0x2B, 0x2C, 0x2D, 0x64, 0x65, 0x66, 0x69, 0x6A, 0x6D, 0x8D, 0x8F,
    0x92, 0x94, 0x95, 0xB3, 0xBB, 0xF1, 0xF3, 0xF5, 0xF7, 0xF8,
})


def tap_saves(enum: str, code: int) -> bool:
    """Whether a ``deviceFunction*`` control's own tap saves its position.

    Some layouts list a preset's save as a second control under the preset's
    name (HCRM's memory 1 is ``2B`` and ``2E``), and FIRM and FRRM swap the two:
    a tap saves Reading (``F3``) and a long press recalls it (``F2``).
    """
    if code not in _PRESET_SAVES:
        return False
    control = classify(function_label(enum))
    return control is not None and control.kind in (Kind.PRESET, Kind.MEMORY)


def screen_label(text: str) -> str:
    """Tidy a vendor screen label: one line, no shouting, known typos fixed."""
    words = " ".join(text.split())
    words = _SCREEN.get(words, words)
    for old, new in (("Massger", "Massager"), ("Virbration", "Vibration")):
        words = words.replace(old, new)
    result = []
    for word in words.split(" "):
        if word.isupper() and len(word) > 1 and word not in _KEEP_UPPER and not _SLOT.match(word):
            # Keep slash-joined acronyms such as TV/READ readable.
            word = "/".join(
                part if part in _KEEP_UPPER else part.capitalize() for part in word.split("/")
            )
        result.append(word)
    label = " ".join(result)
    return label[:1].upper() + label[1:]


_RESOURCE_WORDS: Final[dict[str, str]] = {
    "msg": "massage",
    "msg1": "massage 1",
    "msg2": "massage 2",
    "ubl": "underbed light",
    "zg": "Zero Gravity",
    "zg2": "Zero Gravity 2",
    "tv": "TV",
    "snore": "Anti-snore",
    "inc": "up",
    "dec": "down",
    "fir": "1",
    "sec": "2",
    "first": "1",
    "second": "2",
    "third": "3",
    "fourth": "4",
    "fifth": "5",
    "sixth": "6",
    "lean": "tilt",
    "flat2": "Flat 2",
    "swtch": "switch",
    "btn": "",
    "com": "",
    "k": "",
    "pos": "",
    "new": "",
    "old": "",
    "old2": "",
    "return": "",
    "back": "",
}


# Resources whose words alone mislead: the remote's Set key arms programming and
# saves nothing itself, and the light key of the massage remotes is the light.
_RESOURCE_NAMES: Final[dict[str, str]] = {
    "com_set_old": "Program",
    "k_set_old": "Program",
    "com_msg_ubl_on_off_old": "Underbed light on/off",
}

# The apps draw "Factory Reset" on all of these: EQRM's is the snore one, GXRM's the motor one.
_RESET_RESOURCES: Final = frozenset({"com_reset", "k_reset", "k_snore_reset", "k_motor_reset"})

# The music keys drive the bed's own speaker: named as ``MH_CODES`` names their
# command codes. Only for buttons keyed by node; Jerome keys its buttons by
# name, so renaming them would change their unique IDs.
MUSIC_RESOURCE_NAMES: Final[dict[str, str]] = {
    resource: MUSIC_KEYS[code]
    for resource, code in (
        ("k_previous", 0xD2),
        ("k_next", 0xD3),
        ("k_volume_up", 0xD4),
        ("k_volume_down", 0xD5),
        ("k_vibration", 0xD6),
        ("k_start_pause", 0xD7),
        ("k_on_off", 0xD8),
        ("adjust_volume", 0xB7),
        ("swtch_music", 0xB8),
        ("turn_off_music", 0xB9),
    )
}


def resource_label(name: str) -> str:
    """Name an app control from its Android string resource, e.g. ``com_m1_set``."""
    if name.startswith("Control "):
        return "Button " + name.removeprefix("Control ")
    if (named := _RESOURCE_NAMES.get(name)) is not None:
        return named
    if name.replace(" ", "_") in _RESET_RESOURCES:
        return "Factory reset"
    words = name.replace("_", " ").split()
    save = any(w in ("set", "save") for w in words)
    out: list[str] = []
    for word in words:
        if word in ("set", "save"):
            continue
        if word not in _RESOURCE_WORDS and not re.fullmatch(r"m\d", word):
            word = re.sub(r"^([a-z]+)(\d+)$", r"\1 \2", word)
        word = re.sub(r"^(\d+)min$", r"\1 min", word)
        for part in word.split():
            mapped = _RESOURCE_WORDS.get(part, part)
            if mapped:
                out.extend(mapped.split())
    # "1 2 up" names motors; join their numbers.
    if out and out[0].isdigit():
        out.insert(0, "motor")
    joined: list[str] = []
    for word in out:
        if word.isdigit() and joined and joined[-1][-1].isdigit() and joined[-2:-1] != ["intensity"]:
            joined[-1] += "+" + word
        else:
            joined.append(word)
    text = " ".join(joined).replace("on off", "on/off")
    label = _sentence(text.split()) if text else "Button"
    for proper in ("Zero gravity", "Anti-snore"):
        label = label.replace(proper.lower(), proper)
    label = label.replace("Zero gravity", "Zero Gravity").replace("zero gravity", "Zero Gravity")
    label = re.sub(r"^Massage (\d+) min$", r"Massage timer \1 minutes", label)
    if save and not label.startswith(("M", "TV", "Zero Gravity", "Anti-snore")):
        label = label[:1].lower() + label[1:]
    return f"Save {label}" if save else label


# Later remotes reuse the first ones' single-byte codes for other keys, and the apps keep the
# first key's resource name ("k_m1_set_old2"). These name such a key after what the app draws.
# "_btn" keeps the light key the button it was released as, not a light entity.
REUSED_CODES: Final[dict[str, dict[int, str]]] = {
    "A3RM": {0x46: "k_ubl_on_off_btn"},
    "BERM": {
        0x36: "k_ubl_on_off_btn",
        0x42: "k_motor3_up_old", 0x43: "k_motor3_down_old",
        0x44: "k_motor4_up_old", 0x45: "k_motor4_down_old",
    },
    "GVRM": {
        0x31: "k_motor1_up_old", 0x32: "k_motor1_down_old", 0x35: "k_msg1_on_off_old",
        0x37: "k_msg1_intensity_inc_old", 0x38: "k_msg1_intensity_dec_old",
        0x42: "k_tv_back_old", 0x43: "k_lounge_back_old", 0x44: "k_zg_back_old",
        0x45: "k_flat_old", 0x46: "k_ubl_on_off_btn",
    },
    "MMRM": {0x49: "k_msg_off_old"},
    "R2RM": {
        0x46: "k_ubl_on_off_btn",
        0x48: "k_msg2_intensity_inc_old", 0x49: "k_msg1_intensity_inc_old",
        0x4A: "k_msg1_intensity_dec_old", 0x4B: "k_msg2_intensity_dec_old",
    },
    "TWRM": {0x32: "k_flat_old"},
    "TZRM": {0x32: "k_flat_old", 0x42: "k_motor3_up_old", 0x43: "k_motor3_down_old"},
}


def drawn_label(layout: str, code: int | None) -> str | None:
    """Name the key behind a reused single-byte ``code``; None when the app's own name is right."""
    drawn = REUSED_CODES.get(layout, {}).get(code) if code is not None else None
    return resource_label(drawn) if drawn else None


# These remotes have no massage key: they run fans with codes that are massage on every other
# remote, as the pictures and the "Fan Function" heading of the apps' pages show. Kept apart from
# ``REUSED_CODES``, whose corrected keys also take the shape of what they draw: these entities
# keep their released shape and are only shown as fans (``key_names.py``).
_FANS: Final = {0x4C: "Head fan", 0x4E: "Foot fan", 0x5E: "Fan off"}
_FAN_HOURS: Final = {
    0x5F: "Fan timer 2 hours", 0x63: "Fan timer 3 hours", 0x61: "Fan timer 5 hours",
}
_FAN_DIRECTIONS: Final = {0x48: "Fan mode", 0x49: "Fan clockwise", 0x4A: "Fan counterclockwise"}
FAN_KEYS: Final[dict[str, dict[int, str]]] = {
    "D1RM": {**_FANS, **_FAN_HOURS},
    "D3RM": {**_FANS, **_FAN_HOURS},
    # Its timer slider has an off code of its own.
    "D9RM": {**_FANS, **_FAN_HOURS, 0x8B: "Fan timer off"},
    # Sold by name: the Casper Base family of apps draws the fans for this product alone.
    "NEB300": {**_FANS, **_FAN_HOURS},
    # Some older apps have one "Wave" key here where the others have the two directions.
    "J2RM": {**_FANS, **_FAN_DIRECTIONS, **_FAN_HOURS, 0x39: "Fan wave"},
    "J3RM": {**_FANS, **_FAN_DIRECTIONS, **_FAN_HOURS, 0x39: "Fan wave"},
    "J7RM": {**_FANS, **_FAN_DIRECTIONS, **_FAN_HOURS},
    "ZERM": {
        **_FANS, 0x48: "Fan mode", 0x5E: "Fan timer or off",
        0x5F: "Fan timer 10 minutes", 0x63: "Fan timer 20 minutes", 0x61: "Fan timer 30 minutes",
    },
    "ZWRM": {**_FANS, 0x48: "Fan mode", 0x5E: "Fan timer or off", **_FAN_HOURS},
}


def key_code(framed: int | None, raw: int | None) -> int | None:
    """The code a key goes by, whichever operand the connection sends.

    BERM's off key sends the code of its 15 minute timer; its older code is Massage off.
    """
    return raw if (framed, raw) == (0x5F, 0x47) else framed


# ---------------------------------------------------------------- MH family
#
# The Richmat MH-family apps (Revive, Nisco, MLILY Supreme, the RUF apps and
# Bed Tech's classic app) send one command code per control, and each code
# does one thing. Their labels say it in many ways ("Msg Head Intensity Inc",
# "Head Intensity+", "Head+"), so a control is named by its code. Nisco and
# MLILY Supreme name every code ("Massage Head Intensity Inc"); the Richmat app
# names the same codes by enum. A layout's own label still decides when it
# says more than the code, or something else.

# Each control code's name, with the feature it belongs to. Massage controls use
# the words the shared massage descriptions take.
MASSAGE: Final = "massage"
HEAT: Final = "heat"
MUSIC: Final = "music"
FAN: Final = "fan"
LIGHT: Final = "light"
OTHER: Final = "other"
MH_CODES: Final[dict[int, tuple[str, str]]] = {
    0x32: (MASSAGE, "Head massage on/off"),
    0x33: (MASSAGE, "Foot massage on/off"),
    0x34: (MASSAGE, "Massage intensity up"),
    0x35: (MASSAGE, "Massage intensity down"),
    0x36: (MASSAGE, "Massage speed up"),
    0x37: (MASSAGE, "Massage speed down"),
    0x38: (MASSAGE, "Pulse massage"),
    0x39: (MASSAGE, "Wave massage"),
    0x3A: (MASSAGE, "Constant massage"),
    0x47: (MASSAGE, "Massage off"),
    0x48: (MASSAGE, "Massage mode"),
    0x49: (MASSAGE, "Wave massage forward"),
    0x4A: (MASSAGE, "Wave massage reverse"),
    0x4B: (MASSAGE, "Wave massage 3"),
    0x4C: (MASSAGE, "Head massage intensity up"),
    0x4D: (MASSAGE, "Head massage intensity down"),
    0x4E: (MASSAGE, "Foot massage intensity up"),
    0x4F: (MASSAGE, "Foot massage intensity down"),
    0x5A: (MASSAGE, "Massage off and flat"),
    0x5D: (MASSAGE, "Head and foot massage on"),
    0x5E: (MASSAGE, "Head and foot massage off"),
    0x67: (MASSAGE, "Massage intensity 1"),
    0xAF: (MASSAGE, "Massage intensity 2"),
    0x68: (MASSAGE, "Massage intensity 3"),
    0x6F: (MASSAGE, "Head and foot massage on/off"),
    # The second head and foot steps never share a model with the first.
    0xA4: (MASSAGE, "Head massage intensity up"),
    0xA5: (MASSAGE, "Foot massage intensity up"),
    0xE0: (MASSAGE, "Lumbar massage intensity up"),
    0x9C: (HEAT, "Heat off"),
    0x9D: (HEAT, "Heat low"),
    0x9E: (HEAT, "Heat medium"),
    0x9F: (HEAT, "Heat high"),
    0xA0: (HEAT, "Heat on/off"),
    0xB7: (MUSIC, MUSIC_KEYS[0xB7]),
    0xB9: (MUSIC, MUSIC_KEYS[0xB9]),
    0xC4: (MUSIC, MUSIC_KEYS[0xC4]),
    0xD2: (MUSIC, MUSIC_KEYS[0xD2]),
    0xD3: (MUSIC, MUSIC_KEYS[0xD3]),
    0xD4: (MUSIC, MUSIC_KEYS[0xD4]),
    0xD5: (MUSIC, MUSIC_KEYS[0xD5]),
    0xD6: (MUSIC, MUSIC_KEYS[0xD6]),
    0xD7: (MUSIC, MUSIC_KEYS[0xD7]),
    0xD8: (MUSIC, MUSIC_KEYS[0xD8]),
    0xE1: (FAN, "Fan 1 intensity up"),
    0xB8: (MUSIC, MUSIC_KEYS[0xB8]),
    0x50: (LIGHT, "Light"),
    0x75: (LIGHT, "Under-bed light off"),
    # The motor page's lock key: the smart set lock (its dedicated switch sends it too).
    0x84: (OTHER, "Smart set lock on/off"),
}


def remote_music_name(code: str | None) -> str | None:
    """A Richmat remote's music key by its operand: its resource ("Next", "On/off") is too terse."""
    try:
        return MUSIC_KEYS.get(int(code, 16)) if code else None
    except ValueError:
        return None


# Words a label may add to its code's name without saying anything else: the
# Nisco catalog's "Massage Head Foot Intensity Inc" is the code every other app
# calls "Intensity+".
_MH_SCOPE: Final[dict[int, frozenset[str]]] = {
    **dict.fromkeys((0x34, 0x35, 0x36, 0x37), frozenset({"head", "foot"})),
    0x5A: frozenset({"reset"}),
}
# The timer codes set the duration their label states: one code is 10 minutes
# on one model and 2 hours on another.
_MH_TIMERS: Final[dict[int, str]] = {
    0x5F: MASSAGE, 0x60: MASSAGE, 0x61: MASSAGE, 0x63: MASSAGE, 0xA1: HEAT, 0xA2: HEAT,
}
_FEATURE_WORDS: Final[dict[str, frozenset[str]]] = {
    MASSAGE: frozenset({"massage", "vibration"}),
    HEAT: frozenset({"heat", "heating", "warm"}),
    MUSIC: frozenset({"music", "bluetooth", "volume", "usb", "track", "song"}),
    FAN: frozenset({"fan", "fans"}),
    LIGHT: frozenset({"light", "lights", "lamp"}),
}
# Spellings a label uses for one word; the empty string drops the word.
_SAME: Final[dict[str, str]] = {
    "msg": "massage",
    "massager": "massage",
    "inc": "up",
    "dec": "down",
    "+": "up",
    "-": "down",
    "virbration": "vibration",
    "ubl": "underbed light",
    "led": "light",
    "min": "minutes",
    "mins": "minutes",
    "minute": "minutes",
    "hour": "hours",
    "h": "hours",
    "all": "",
    "both": "",
    "level": "",
    "switch": "on/off",
    "toggle": "on/off",
}
_TOGGLES: Final = re.compile(r"\b(?:on[ /]?off|start[ /]?stop)\b")
_PLAY: Final = re.compile(r"\b(?:pause[ /]?start|start[ /]?pause|pause[ /]?play|play[ /]?pause|pause)\b")


def _words(label: str, *, fillers: bool = False) -> list[str]:
    """A label's words, lower case, in one spelling."""
    text = " ".join(label.replace("\\n", " ").replace("_", " ").split()).lower()
    text = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", text)
    text = re.sub(r"(?<=\w)([+-])$", r" \1", text)
    text = _PLAY.sub("play/pause", _TOGGLES.sub("on/off", text))
    words: list[str] = []
    for word in text.replace(":", " ").split():
        same = _SAME.get(word, word)
        words.extend((same or word).split() if fillers else same.split())
    return words


def _feature_of(words: list[str]) -> str | None:
    return next((f for f, known in _FEATURE_WORDS.items() if known & set(words)), None)


def _with_feature(feature: str, words: list[str]) -> str:
    text = " ".join(words)
    if feature in _FEATURE_WORDS and _feature_of(words) != feature:
        text = f"{feature} {text}"
    return text[:1].upper() + text[1:]


def richmat_mh_timer_minutes(code: int, label: str) -> int | None:
    """The minutes a Richmat MH-family massage timer control sets, as its label states."""
    if _MH_TIMERS.get(code) != MASSAGE:
        return None
    text = " ".join(_words(label))
    duration = re.search(r"(\d+) (minutes|hours)|(minutes|hours) (\d+)", text)
    if duration is None or _feature_of(text.split()) not in (None, MASSAGE):
        return None
    number, unit = int(duration[1] or duration[4]), duration[2] or duration[3]
    return number * 60 if unit == "hours" else number


def richmat_mh_name(code: int, label: str, *, massage_page: bool = False) -> tuple[str, bool]:
    """Name a Richmat MH-family control, and say whether the catalogs establish it.

    A label that only says part of what its code does ("Head+") takes the
    code's name. A toggle label keeps its own button ("Start Stop" is "Massage
    on/off"). A label that names another feature or action keeps its words and
    is not established, nor is a code no catalog names.
    """
    words = _words(label)
    text = " ".join(words)
    if code in _MH_TIMERS and (
        duration := re.search(r"(\d+) (minutes|hours)|(minutes|hours) (\d+)", text)
    ):
        number, unit = duration[1] or duration[4], duration[2] or duration[3]
        return _with_feature(_MH_TIMERS[code], ["timer", number, unit]), True
    if code in MUSIC_KEYS:
        # A speaker key has one name, whatever an app's label calls it.
        return MUSIC_KEYS[code], True
    shown = _words(label, fillers=True)
    if code not in MH_CODES:
        # A massage page's plain on/off or off button says what it does even where
        # other layouts give its code another use (VERM's 61 "Start Stop", "All Off").
        core = [w for w in words if w not in _FEATURE_WORDS[MASSAGE]]
        if core and core[-1].isdigit():
            core.pop()
        if massage_page and core in (["on/off"], ["off"]):
            return _with_feature(MASSAGE, core), True
        return _with_feature(MASSAGE if massage_page else OTHER, shown), False
    feature, name = MH_CODES[code]
    known = _words(name)
    own = _FEATURE_WORDS.get(feature, frozenset())
    core = [w for w in words if w not in own]
    # An app's counter ("All Off2") repeats its control.
    if core and core[-1].isdigit() and not any(w.isdigit() for w in known):
        core.pop()
    # A bare symbol, or part of what the code does ("Head+"), names the code.
    if not re.search(r"[a-z]", text) or set(core) <= set(known) - own | _MH_SCOPE.get(code, set()):
        return name, True
    if _feature_of(words) not in (None, feature):
        return screen_label(" ".join(shown)), False
    # A toggle where the code turns the feature on or off: the label's own button.
    if core == ["on/off"] and {"on", "off", "on/off"} & set(known):
        return _with_feature(feature, core), True
    return _with_feature(feature, shown), False


# A preset's name in the shared words, by the labels the apps give it.
_PRESET_NAMES: Final[dict[str, tuple[str, ...]]] = {
    "Zero gravity": ("zg", "zero g", "zero gravity", "zg 3", "zg 4", "space"),
    "Zero gravity 2": ("zg 2", "zero g 2", "zero gravity 2"),
    "Anti-snore": (
        "snore", "anti snore", "anti-snore", "anti snore 3", "anti snoring", "anti-snoring",
        "snoring intervention", "snore intervention", "snoring intervention anti snore",
        "text snore intercept", "anti ronquidos",
    ),
    "TV": ("tv", "tv position"),
    "Lounge": ("lounge", "lounge position"),
    "Yoga": ("yoga", "yoga position", "xiaofeiyan"),
    "Reading": ("read", "reading", "reading position"),
    "Movie": ("movie", "movie watching", "movie viewing"),
    "Relieving stress": ("relieving stress", "erlieving stress"),
    "Flat 2": ("flat 2",),
    "Flat sleep": ("flat sleep", "flat sleeping"),
    "One-click head up": ("one-click head up", "head up only"),
    "One-click foot up": ("one-click foot up", "foot up only"),
    "Get-up assist": ("help get up", "assist", "assisted rise", "up", "get-up assist"),
    "Lumbar position": ("lumbar", "lumbar pos", "lumbar model"),
    "Pressure relief position": ("release press", "releasing press"),
    "Motion massage 15 minutes": ("v 15", "motor keep 15"),
    "Motion massage 30 minutes": ("v 30", "motor keep 30"),
    "Sleep aid": ("sleep aid", "sleep aid mode 1", "lull", "one-tap sleep aid"),
    "Sleep aid 2": ("one-tap sleep aid 2",),
    "Sleep aid 3": ("one-tap sleep aid 3",),
    "Sleeping": ("sleeping",),
    "Sleep": ("sleep",),
    "Timed flat": ("timing levelling",),
    "Factory reset": ("factory reset",),
    "Head up foot down": ("head up foot down",),
    "Head down foot up": ("head down foot up",),
    "Head up foot up": ("head up foot up",),
}
# The presets every app knows, which name one position only.
SHARED_PRESETS: Final = frozenset({"Zero gravity", "Zero gravity 2", "Anti-snore", "TV", "Lounge", "Yoga", "Reading"})
_PRESET_ALIASES: Final = {alias: name for name, aliases in _PRESET_NAMES.items() for alias in aliases}
# Words some catalogs append to a preset's label: its recall or save role, or
# an extraction note.
_PRESET_NOTES: Final = re.compile(
    r"(?:\s+(?:back|set|save|primary|recall/action|mode))+$", re.IGNORECASE
)
_MEMORY_LABEL: Final = re.compile(r"(?:m|mem|memory)\s*(?P<slot>[1-9])?(?: [a-e])?", re.IGNORECASE)


def preset_name(label: str, *, slot: int | None = None) -> str:
    """A recalled preset's name: the shared words, or the app's own name for it.

    ``slot`` is the memory slot a recall code stands for, which names a label
    that only says "M" or "Memory".
    """
    text = " ".join(label.replace("\\n", " ").split())
    text = _PRESET_NOTES.sub("", text).strip() or text
    if (memory := _MEMORY_LABEL.fullmatch(text)) and (memory["slot"] or slot):
        return f"Memory {memory['slot'] or slot}"
    if position := re.fullmatch(r"pos\s*(\d)", text, re.IGNORECASE):
        return f"Position {position[1]}"
    text = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", text)
    if (name := _PRESET_ALIASES.get(text.lower())) is not None:
        return name
    return screen_label(text)


# The Richmat app names its actions by enum. These read as the MH family's names
# for the same controls; every other enum reads well as ``function_label`` gives it.
_APP_NAMES: Final[dict[str, str]] = {
    "MassageModeChange": "Massage mode",
    "MassageModeAllOff": "Massage off",
    "MassageModeAllOn": "Massage on",
    "MassageModePulse": "Pulse massage",
    "MassageModeWave": "Wave massage",
    "MassageModeConstant": "Constant massage",
    "MassageModeWaveFirstMode": "Wave massage 1",
    "MassageModeWaveSecondMode": "Wave massage 2",
    "MassageModeWaveThirdMode": "Wave massage 3",
    "Massage1OpenOrClose": "Head massage on/off",
    "Massage2OpenOrClose": "Foot massage on/off",
    "MassageHeadOff": "Head massage off",
    "MassageFootOff": "Foot massage off",
    "MassageHeadInstensFirstMode": "Head massage level 1",
    "MassageHeadInstensSecondMode": "Head massage level 2",
    "MassageHeadInstensThirdMode": "Head massage level 3",
    "MassageFootInstensFirstMode": "Foot massage level 1",
    "MassageFootInstensSecondMode": "Foot massage level 2",
    "MassageFootInstensThirdMode": "Foot massage level 3",
    "MassageInstensityFirstGear": "Massage intensity 1",
    "MassageInstensitySecondGear": "Massage intensity 2",
    "MassageInstensityThirdGear": "Massage intensity 3",
    "MassageLumbarInstensityStrengthen": "Lumbar massage intensity up",
    "Massage15MinuteUpAndDown": "Motion massage 15 minutes",
    "Massage30MinuteUpAndDown": "Motion massage 30 minutes",
    "Massage15MinuteSpineGuard": "Spine guard massage 15 minutes",
    "MotorAndMassageAllOff": "Motor and massage off",
    "MotorReset2": "Flat 2",
    "BedLight": "Light",
    "BedLightClose": "Light off",
    "MassageFanInstensityStrengthen": "Fan 1 intensity up",
    "Fan1InstensityStrengthen": "Head fan intensity up",
    "Fan2InstensityStrengthen": "Foot fan intensity up",
    "FanAllOff": "Fan off",
    "FanChangeMode": "Fan mode",
    "FanForwardAndBackwardChange": "Fan forward/reverse",
    "FanTimer2Hour": "Fan timer 2 hours",
    "FanTimer3Hour": "Fan timer 3 hours",
    "FanTimer5Hour": "Fan timer 5 hours",
    "HeatingSwitch": "Heat on/off",
    "HeatingOff": "Heat off",
    "HeatingLowGear": "Heat low",
    "HeatingMiddleGear": "Heat medium",
    "HeatingHighGear": "Heat high",
    "Heating30Min": "Heat timer 30 minutes",
    "Heating60Min": "Heat timer 60 minutes",
    "SwingModeSwitch": "Swing mode",
    "SwingOnAndOff": "Swing on/off",
    "AntiPinchSensitivityModeChange": "Anti-pinch sensitivity",
}


def richmat_app_name(enum: str, label: str) -> tuple[str, bool]:
    """Name a Richmat app action, and say whether the catalog establishes it.

    The enum says what the action is; a fixed timer takes the duration the
    product's own label shows ("2h" on a 10-minute enum). A label naming another
    feature than the enum keeps its own words and is not established.
    """
    short = enum
    for prefix in _PREFIXES:
        short = short.removeprefix(prefix)
    if (minutes := re.fullmatch(r"Massage(\d+)MinuteTimer", short)) is not None:
        words = _words(label)
        duration = re.search(r"(\d+) (minutes|hours)", " ".join(words))
        return f"Massage timer {duration[0] if duration else f'{minutes[1]} minutes'}", True
    if short in _MUSIC_ENUMS:
        return _MUSIC_ENUMS[short], True
    name = _APP_NAMES.get(short) or function_label(enum)
    words = _words(label)
    own = _feature_of(_words(name))
    if (shown := _feature_of(words)) is not None and shown != own and own is not None:
        return screen_label(" ".join(_words(label, fillers=True))), False
    # A toggle label on an on or off action: the product's own button.
    toggle = [w for w in words if w not in _FEATURE_WORDS.get(own or "", ())] == ["on/off"]
    if toggle and re.search(r"(?<!/)\b(?:on|off)$", name):
        return re.sub(r"(?<!/)\b(?:on|off)$", "on/off", name), True
    return name, True
