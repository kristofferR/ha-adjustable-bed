"""Model names and BLE inputs from the accepted Sleep Assist Pro picker."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final

from ..codec.sleep_assist_pro import Route


@dataclass(frozen=True, slots=True)
class PickerModel:
    name: str
    category: int
    presets: tuple[str, ...]
    massage: frozenset[str]
    light: bool
    rgb: bool
    motion: tuple[int, int, int, int] | None = None


def _model(
    name: str,
    category: int,
    presets: str,
    massage: str,
    light: bool,
    rgb: bool,
    motion: tuple[int, int, int, int],
) -> PickerModel:
    return PickerModel(
        name, category, tuple(presets.split()), frozenset(massage.split()), light, rgb, motion
    )


ONLINE_MODELS: Final = {
    "1": _model("ErgoSportive", 1, "o3 o4", "m1 m2 m3 m4", True, False, (70, 50, 1800, 50)),
    "2": _model("Ergo Slim", 1, "o3 o4", "", True, False, (60, 50, 1800, 50)),
    "3": _model("330 Smart", 1, "o3 o4", "m1 m2 m3 m4", True, False, (60, 60, 1800, 60)),
    "4": _model("403H", 1, "o3 o4", "", False, False, (25, 63, 1800, 63)),
    "5": _model("Ergo Pure", 1, "o3 o4", "", False, False, (25, 63, 1800, 63)),
    "6": _model("3370 Expanding", 1, "o3 o4", "", True, False, (40, 60, 1800, 60)),
    "7": _model("ErgoSmart", 1, "o1 o2 o3 o4", "m1 m2 m5 m6", True, False, (50, 65, 1800, 60)),
    "8": _model("Sleeplink", 1, "o1 o2 o3 o4", "m1 m2 m5 m6", True, False, (40, 60, 1800, 60)),
    "9": _model("ErgoStyle", 1, "o1 o3 o4", "m1 m5 m6", False, False, (35, 55, 1800, 50)),
    "10": _model("Ergo Elegant", 1, "o1 o2 o3 o4", "m1 m2 m5 m6", True, False, (40, 60, 1800, 60)),
    "11": _model("Emma Motion Base", 1, "o1 o3 o4", "m1 m5 m6", False, False, (25, 50, 1800, 50)),
    "12": _model(
        "Eellness(relax,renew,restore,rewind)",
        1,
        "o1 o3 o4",
        "m1 m5 m6",
        False,
        False,
        (25, 50, 1800, 50),
    ),
    "13": _model("ErgoExpanding Smart", 1, "o3 o4", "m1 m5 m6", True, False, (25, 50, 1800, 50)),
    "14": _model(
        "Dunlopillo Motion Base", 1, "o1 o3 o4", "m1 m5 m6", False, False, (25, 50, 1800, 50)
    ),
    "15": _model("4191 Smart", 1, "o1 o3 o4", "m1 m2 m5 m6", False, False, (40, 60, 1800, 60)),
    "16": _model("330Expanding Smart", 1, "o3 o4", "m1 m2 m3 m4", True, False, (30, 60, 1800, 60)),
    "17": _model(
        "Three Star 400", 1, "o1 o2 o3 o4", "m1 m2 m5 m6", True, False, (40, 60, 1800, 60)
    ),
    "18": _model("4197", 1, "o7 o3 o4", "m1 m5 m6", False, False, (25, 50, 1800, 50)),
    "19": _model("3590/359H", 1, "o1 o2 o3 o4", "m1 m2 m5 m6 m8", True, False, (40, 60, 1800, 60)),
    "20": _model("355", 1, "o1 o2 o3 o4", "m1 m2 m3 m4 m5 m6 m8", True, False, (40, 60, 1800, 60)),
    "21": _model("ErgoFlex 2.0 Smart", 1, "o2 o3 o4", "m6", True, False, (40, 60, 1800, 60)),
    "25": _model("DawnHouse", 3, "o1 o5 o6 o3", "m11 m2", True, False, (33, 60, 40, 60)),
    "26": _model("RIO ECO", 3, "o2 o3 o4", "m1 m6 m7 m8 m5", True, False, (33, 60, 40, 60)),
    "22": _model(
        "ErgoFlex 3.0 Massage", 1, "o1 o2 o3", "m5 m6 m1", True, False, (40, 60, 1800, 60)
    ),
    "23": _model("ErgoFlex 3.0 Lumbar", 1, "o1 o2 o3 o4", "m6 m8", True, False, (40, 60, 1800, 60)),
    "24": _model("4166", 1, "o1 o2 o3 o4", "m1 m5 m6", True, False, (40, 60, 1800, 60)),
    "27": _model("ErgoFlex 1.0", 2, "", "", False, False, (40, 60, 1800, 60)),
    "28": _model("ErgoFlex 2.0", 2, "o1 o2 o3", "m6", True, False, (55, 60, 1800, 60)),
    "29": _model("20th ANNI", 3, "o1 o2 o4", "m1 m5 m6 m8 m7", True, False, (40, 60, 1800, 60)),
    "30": _model("default", 1, "", "", False, False, (40, 60, 1800, 60)),
    "31": _model("SIMONS SA 3410S", 1, "o3 o4", "m1 m2 m5 m6", False, False, (40, 60, 1800, 60)),
    "32": _model("Rio 5.0 Smart", 1, "o1 o2 o3 o4", "m1 m5 m6 m8", True, False, (40, 60, 1800, 60)),
    "33": _model("SMART TEC 5627", 1, "o1 o3 o4", "m6", False, False, (40, 60, 1800, 60)),
    "34": _model("5627 Flex3.0 M", 1, "o1 o2 o3", "m1 m5 m6", True, False, (40, 60, 1800, 60)),
    "35": _model(
        "Moments Eco Smart Bed", 1, "o2 o3 o4", "m1 m5 m6 m7 m8", True, False, (40, 60, 1800, 60)
    ),
    "36": _model("Ortobom 3350", 2, "o1 o2 o3", "m1 m5 m6", True, False, (40, 60, 1800, 60)),
    "37": _model("4193", 2, "o1 o3", "", True, False, (40, 60, 1800, 60)),
    "38": _model("828", 2, "o1 o2 o3 o4", "m1 m2 m5 m6", True, False, (40, 60, 1800, 60)),
    "39": _model("4194RGB", 2, "o2", "m9", True, True, (40, 60, 1800, 60)),
    "40": _model("SMART TEC 4193", 2, "o1 o2", "", False, False, (40, 60, 1800, 60)),
    "41": _model("EZI MAID", 2, "", "", False, False, (40, 60, 1800, 60)),
    "42": _model("4184", 2, "", "", False, False, (40, 60, 1800, 60)),
    "43": _model("Aeroflex 5623", 2, "o1 o2 o3 o4", "m6 m8", False, False, (40, 60, 1800, 60)),
    "44": _model("Aeroflex 4308", 2, "o1 o2", "m8", False, False, (40, 60, 1800, 60)),
    "45": _model("ErgoBasic-4087", 2, "o1 o2 o3", "", False, False, (40, 60, 1800, 60)),
    "46": _model("ErgoBalance-4168", 2, "o1 o2 o3", "", False, False, (40, 60, 1800, 60)),
    "47": _model(
        "Ergocomfort 5680/568H", 2, "o1 o2 o3 o4", "m1 m3 m4", True, False, (40, 60, 1800, 60)
    ),
    "48": _model(
        "ErgoBalance Pro-4168+", 2, "o1 o2 o3 o4", "m1 m3 m4", True, False, (40, 60, 1800, 60)
    ),
    "49": _model("ErgoDuetto-4367/4364", 2, "o1", "m10", True, False, (40, 60, 1800, 60)),
    "50": _model("4180", 2, "o2 o3", "m1 m2 m3 m4 m7 m8", True, False, (40, 60, 1800, 60)),
    "51": _model("Rosen 4165", 2, "", "", False, False, (40, 60, 1800, 60)),
    "52": _model("Flex3 Massage", 2, "o1 o2 o3", "m5 m6 m1", True, False, (40, 60, 1800, 60)),
    "53": _model("20th Anniversary", 2, "o1 o2 o3 o4", "m1 m2", True, False, (40, 60, 1800, 60)),
    "54": _model("SIMONS SA 3410S", 2, "o3 o4", "m1 m2 m5 m6", False, False, (40, 60, 1800, 60)),
    "55": _model("Chaide 4166", 2, "o3 o4", "m1 m5 m6", False, False, (40, 60, 1800, 60)),
    "56": _model(
        "Symbol Mattress", 2, "o1 o2 o3 o4", "m1 m2 m5 m6", True, False, (40, 60, 1800, 60)
    ),
    "57": _model("6910", 2, "o1 o2 o3 o4 o5", "m1 m5 m6 m7", True, False, (40, 60, 1800, 60)),
    "58": _model("3350", 2, "o1 o3 o4", "m1 m5 m6", True, False, (40, 60, 1800, 60)),
    "59": _model("4166", 2, "o1 o2 o3 o4", "m5 m6", True, False, (40, 60, 1800, 60)),
    "60": _model("8200", 2, "o2 o3", "m5 m6", True, False, (40, 60, 1800, 60)),
    "61": _model("Euro Mattress", 2, "o1 o2 o3 o4", "m1 m2 m5 m6", True, False, (40, 60, 1800, 60)),
    "62": _model("8280", 2, "o3 o4", "m5 m6", True, False, (40, 60, 1800, 60)),
    "63": _model("822H", 2, "o2 o3", "m1 m5 m6", True, False, (40, 60, 1800, 60)),
    "64": _model(
        "Ergo Premium 5620", 2, "o1 o3 o4", "m1 m5 m6 m8", True, False, (40, 60, 1800, 60)
    ),
    "65": _model("567H Flex2", 2, "o2 o3 o4", "m5 m6", True, False, (40, 60, 1800, 60)),
    "66": _model("4193 RGB", 2, "o1 o3 o4", "m5 m6", True, True, (40, 60, 1800, 60)),
    "67": _model("567H Flex1", 2, "", "m5 m6", False, False, (40, 60, 1800, 60)),
    "68": _model("Flex3 Lumbar", 2, "o1 o2 o3 o4", "m6 m8", True, False, (40, 60, 1800, 60)),
    "69": _model("ErgoBalance 100", 2, "k1 k3", "", False, False, (40, 60, 1800, 60)),
    "70": _model("3051 High-end", 1, "o1 o3 o8", "m1 m5 m6", True, False, (2300, 60, 1800, 60)),
    "71": _model("Aeroflex 411H", 2, "o1 o2", "m1 m5 m6 m11", False, False, (40, 60, 1800, 60)),
    "72": _model(
        "Amos Bed Flex 3.0 Lumbar", 2, "o1 o2 o3 o4", "m1 m8 m6", True, False, (40, 60, 1800, 60)
    ),
    "73": _model("ErgoBalance 400", 2, "o1", "m5 m6 m1 m10", True, False, (40, 60, 1800, 60)),
    "74": _model("ErgoBalance 200", 2, "o1 o3 o4", "", False, False, (40, 60, 1800, 60)),
    "75": _model("ErgoBalance 300", 2, "o1 o3 o8", "m5 m6 m1", True, False, (40, 60, 1800, 60)),
    "76": _model(
        "ErgoBalance 500", 2, "o1 o2 o3 o8", "m1 m5 m6 m8", True, False, (40, 60, 1800, 60)
    ),
    "77": _model("Spring Gaia", 2, "o1 o2 o4 o3", "m4 m3 m1", True, False, (40, 60, 1800, 60)),
    "78": _model("Spring Bio", 1, "o1 o2 o3 o4", "m3 m4 m1", True, False, (55, 80, 1800, 60)),
    "79": _model("SMART TEC 3370", 1, "o1 o3 o4", "m6", False, False, (40, 60, 1800, 60)),
    "82": _model("Lite4.0", 2, "o1 o3 o4", "", True, False, (40, 60, 1800, 60)),
    "80": _model(
        "Dunlopillo KR 4208 ECO", 4, "o2 o3 o4", "m1 m5 m6 m7 m8", True, False, (40, 60, 1800, 60)
    ),
    "81": _model("AMOS BED 5623", 4, "o1 o2 o3 o4", "m6 m8", True, False, (40, 60, 1800, 60)),
    "83": _model("H", 5, "o1 o3 o4", "m2 m5 m6 m7 m8", True, False, (40, 60, 1800, 60)),
    "84": _model("M1", 5, "o1 o3 o4", "m2 m5 m6", True, False, (40, 60, 1800, 60)),
    "85": _model("M2", 5, "o1 o2 o3 o4", "m2 m5 m6", True, False, (40, 60, 1800, 60)),
    "86": _model("M3", 5, "o3", "m2", False, False, (40, 60, 1800, 60)),
    "87": _model("M4", 5, "o1 o2 o3 o4 o5", "m2 m5 m6", False, False, (40, 60, 1800, 60)),
    "88": _model("M5", 5, "o1 o2 o3", "m1 m5 m6 m8", False, False, (40, 60, 1800, 60)),
    "89": _model("M6", 5, "o1 o2 o3", "m1 m5 m6 m7 m8 m9", True, False, (40, 60, 1800, 60)),
    "90": _model(
        "Symbol Mattress", 5, "o1 o2 o3 o4", "m1 m5 m6 m2", True, False, (40, 60, 1800, 60)
    ),
    "91": _model("Euro Mattress", 5, "o1 o2 o3 o4", "m2 m5 m6", True, False, (40, 60, 1800, 60)),
    "92": _model("8280", 5, "o3 o4", "m2 m5 m6", True, False, (40, 60, 1800, 60)),
    "93": _model("CBP 4166", 2, "o1 o3 o4", "m1 m5 m6", True, False, (40, 60, 1800, 60)),
    "94": _model(
        "ADJUSTABLE BASE MODEL E", 4, "o3 o4 o2", "m1 m5 m6", True, False, (40, 60, 1800, 60)
    ),
    "95": _model(
        "Split Queen Base", 1, "o1 o3 o4", "m1 m5 m6 m8", False, False, (40, 60, 1800, 60)
    ),
    "96": _model(
        "Elite Strom Flex3.0 Massage", 1, "o2 o3 o4", "m1 m5 m6", True, False, (40, 60, 1800, 60)
    ),
    "97": _model("Elite Strom ErgoBox", 2, "", "", False, False, (40, 60, 1800, 60)),
    "98": _model("E-Commerce 1243", 1, "o1 o3 o4", "m1 m5 m6", True, False, (40, 60, 1800, 60)),
    "99": _model(
        "New Ergo Expanding(3361)", 2, "o1 o3 o4", "m1 m5 m6", True, False, (40, 60, 1800, 60)
    ),
    "100": _model(
        "New Ergo Smart(3373)", 1, "o1 o3 o4", "m1 m5 m6", True, False, (40, 60, 1800, 60)
    ),
    "101": _model("4307", 1, "o1 o4 o3", "m1 m5 m6", True, False, (40, 60, 1800, 60)),
}

BUNDLED_MODELS: Final = {
    "64": _model(
        "Ergo Premium 5620", 2, "o1 o3 o4", "m1 m5 m6 m8", True, False, (40, 60, 1800, 60)
    ),
    "69": _model("ErgoBalance 100", 2, "k1 k3", "", False, False, (40, 60, 1800, 60)),
    "73": _model("ErgoBalance 400", 2, "o1", "m1 m5 m6 m10", True, False, (40, 60, 1800, 60)),
    "74": _model("ErgoBalance 200", 2, "o1 o3 o4", "", False, False, (40, 60, 1800, 60)),
    "75": _model("ErgoBalance 300", 2, "o1 o3 o8", "m1 m5 m6", False, False, (40, 60, 1800, 60)),
    "76": _model("ErgoBalance 500", 2, "o1 o3 o8", "m1 m5 m6 m8", True, False, (40, 60, 1800, 60)),
}


@dataclass(frozen=True, slots=True)
class PickerChoice:
    model: PickerModel
    routes: tuple[Route, ...]
    legacy: bool = False
    bundled: bool = False


_CURRENT_ROUTES: Final[dict[int, tuple[Route, ...]]] = {
    1: ("p3",),
    2: ("p2",),
    3: ("p4",),
    4: ("p5",),
    5: ("p1",),
}
_LEGACY_ROUTES: Final[dict[int, tuple[Route, ...]]] = {**_CURRENT_ROUTES, 2: ("p1", "p2"), 5: ()}
PICKER_CHOICES: Final = {
    **{
        f"1.2.0:{key}": PickerChoice(row, _CURRENT_ROUTES[row.category])
        for key, row in ONLINE_MODELS.items()
    },
    **{
        f"1.1.3:{key}": PickerChoice(row, _LEGACY_ROUTES[row.category], legacy=True)
        for key, row in ONLINE_MODELS.items()
        if _LEGACY_ROUTES[row.category]
    },
    **{
        f"bundled-1.1.3:{key}": PickerChoice(
            replace(row, massage=row.massage - {"m8"}) if key == "76" else row,
            ("p1", "p2"),
            legacy=True,
            bundled=True,
        )
        for key, row in BUNDLED_MODELS.items()
    },
}

PRESET_TAGS: Final = {
    "o1": "anti_snore",
    "o2": "music",
    "o3": "relax",
    "o4": "tv",
    "o7": "sleep_routine",
    "o8": "demonstration",
}
MODEL_TAGS: Final = frozenset((*PRESET_TAGS, "o5", "o6", "k1", "k3"))
MASSAGE_TAGS: Final = frozenset((*(f"m{i}" for i in range(1, 12)), "k1", "k3"))
_COUNTED_PRESETS: Final = frozenset(("o1", "o2", "o3", "o4", "o8"))
_BASIC: Final = frozenset(("head", "feet", "flat", "zero_g"))
_MASSAGE_ZONES: Final = frozenset(("massage_head_toggle", "massage_feet_toggle"))
_MASSAGE_LEVELS: Final = frozenset(
    ("massage_head_up", "massage_head_down", "massage_feet_up", "massage_feet_down")
)
_TIMER: Final = frozenset(("massage_timer",))
_ALL: Final = frozenset(("massage_all",))
_ORDINARY_MASSAGE: Final = frozenset(f"m{i}" for i in range(1, 7))
_MASSAGE_WITH_MOTION: Final = frozenset(("m1", "m3", "m4"))
_MASSAGE_LAYOUTS: Final = {
    frozenset(("m1", "m5", "m6")): _TIMER | _MASSAGE_ZONES,
    frozenset(("m1", "m2", "m3", "m4")): _TIMER | _ALL | _MASSAGE_LEVELS,
    _MASSAGE_WITH_MOTION: _TIMER | _MASSAGE_LEVELS,
    _ORDINARY_MASSAGE: _TIMER | _ALL | _MASSAGE_LEVELS | _MASSAGE_ZONES,
    frozenset(("m1", "m2", "m5", "m6")): _TIMER | _ALL | _MASSAGE_ZONES,
}


def _massage_controls(core: frozenset[str]) -> frozenset[str]:
    if core in _MASSAGE_LAYOUTS:
        return _MASSAGE_LAYOUTS[core]
    if core.isdisjoint(("m2", "m3", "m4")) and not core.isdisjoint(("m5", "m6")):
        zone = "head" if "m5" in core else "feet"
        return frozenset((f"massage_{zone}_toggle",)) | (_TIMER if "m1" in core else frozenset())
    return frozenset()


def _motors(tags: frozenset[str], massage: frozenset[str], core: frozenset[str]) -> frozenset[str]:
    if {"m7", "m8"} <= massage:
        return _BASIC | {"tilt", "lumbar"}
    if core >= _MASSAGE_WITH_MOTION and "m2" not in core:
        if core == _MASSAGE_WITH_MOTION and massage.isdisjoint(("m7", "m8")):
            return _BASIC
        return frozenset(("flat", "zero_g"))
    if "m7" in massage:
        return _BASIC | {"tilt"}
    if "m8" in massage:
        return _BASIC | {"lumbar"}
    if "m10" in massage:
        return _BASIC | {"side_b"}
    compact = (tags | massage) & {"k1", "k3"}
    if compact:
        return frozenset("head" if tag == "k1" else "flat" for tag in compact)
    return _BASIC


@dataclass(frozen=True, slots=True)
class PickerControls:
    remote: frozenset[str]
    shortcuts: frozenset[str]
    firmware_gated: frozenset[str]
    light: bool
    ergosportive: bool


def controls_for(row: PickerModel, route: Route) -> PickerControls:
    """Resolve the Remote layout and independent Home shortcuts for this route."""
    tags = frozenset(row.presets)
    core = row.massage & _ORDINARY_MASSAGE
    remote = set(_motors(tags, row.massage, core) | _massage_controls(core))
    shortcuts = {PRESET_TAGS[tag] for tag in tags & {"o2", "o3", "o4"}}
    for zone, zone_tags in (("head", {"m3", "m5"}), ("feet", {"m4", "m6"})):
        if not row.massage.isdisjoint(zone_tags) and remote.isdisjoint(
            (f"massage_{zone}_up", f"massage_{zone}_toggle"),
        ):
            shortcuts.add(f"massage_{zone}_toggle")
    count = len(tags & _COUNTED_PRESETS)
    columns = 0 if not count else min(4, max(2, count))
    slots = tuple(tag for tag in row.presets if tag not in {"o5", "o6"})[:4]
    remote.update(PRESET_TAGS[tag] for tag in slots[:columns] if tag in PRESET_TAGS)
    if route == "p3":
        remote.discard("sleep_routine")
    gated = (
        frozenset((PRESET_TAGS[slots[0]],))
        if (
            columns == 3
            and "o7" in slots
            and slots[0] in PRESET_TAGS
            and slots[:columns].count(slots[0]) == 1
        )
        else frozenset()
    )
    if route != "p3":
        # Only P3 can confirm the firmware for the first three-column widget.
        # Home shortcuts and a second visible copy remain independent.
        remote.difference_update(gated)
    name = row.name.casefold()
    dawn = route in ("p4", "p5") and ("dawnhouse" in name or "dawn house" in name) and {"o5", "o6"} <= tags
    sport = route == "p3" and "ergosportive" in name
    if dawn:
        remote.update(("dawnhouse", "massage_all"))
    if row.rgb and row.light and route in ("p1", "p2", "p3"):
        remote.add("rgb")
    if sport and row.light:
        remote.add("dimmer")
    return PickerControls(
        frozenset(remote), frozenset(shortcuts), gated & (remote - shortcuts), row.light or dawn, sport
    )
