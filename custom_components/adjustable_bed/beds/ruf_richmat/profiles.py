"""Explicit app identities for the RUF, W.Silver, AMERICANSTAR, Bailey and TX remotes.

Each app's catalog is ``data/<app>.json.gz``, generated outside this
repository from its accepted APK Protocol Audit report; no generator is checked in.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import cache
from pathlib import Path
from typing import Final, TypedDict

from ...catalog_json import JsonValue, Node, load
from ...const import RUF_RICHMAT_APPS
from ..richmat_mh.protocol import LEFT_RIGHT_MODES, NUMBERED_MODES
from . import wsilver

DATA_DIR: Final = Path(__file__).with_name("data")

DISPLAY_NAMES = {
    "ruf_betten": "RUF | Betten (Motor 2)",
    "wsilver_products": "W.Silver Products",
    "richmat_americanstar": "AMERICANSTAR (Richmat app)",
    "bailey_bed_control": "Bailey's Bed Control",
    "richmat_tx": "TX (Richmat app)",
}


# route, gesture, kind, app group, app label, opcode, repeat interval ms
type ControlRow = tuple[str, str, str, str, str, int, int]
type Field = JsonValue


class Profile(TypedDict):
    controls: tuple[ControlRow, ...]
    fields: dict[str, Field]


def _codes(node: Node) -> Field:
    return None if node.value is None else [item.text() for item in node.items()]


def _object(node: Node) -> Field:
    return None if node.value is None else {key: item.json() for key, item in node.entries().items()}


_FLAG_FIELDS = (
    "hasAroma", "hasBtnLed", "hasLed", "hasMattress", "hasMusic", "hasNewAlarm", "hasSleep",
    "hasSmartLightLock", "hasSmartSetLock", "hasSnore", "hasSpeech", "isNewAlarm", "newAlarm",
)
_MAP_FIELDS = (
    "alarmMap", "alarmMap2", "massageMap", "massageMap2", "motorMap", "motorMap2", "motorModeMap",
)
# The model fields the catalogs hold, and how each is read.
_FIELDS: dict[str, Callable[[Node], Field]] = {
    **dict.fromkeys(_FLAG_FIELDS, Node.flag),
    **dict.fromkeys(_MAP_FIELDS, _object),
    "alarmList": _codes,
    "snoreList": _codes,
    "sleepType": Node.optional_text,
}


def _control(node: Node) -> ControlRow:
    route, gesture, kind, group, label, opcode, interval = node.row(7)
    return (
        route.text(), gesture.text(), kind.text(), group.text(), label.text(),
        opcode.integer(), interval.integer(),
    )


def _field(key: str, node: Node) -> Field:
    if (read := _FIELDS.get(key)) is None:
        node.fail("a known model field")
    return read(node)


def _profile(node: Node) -> Profile:
    data = node.record("controls", "fields")
    return Profile(
        controls=tuple(_control(row) for row in data["controls"].items()),
        fields={key: _field(key, value) for key, value in data["fields"].entries().items()},
    )


# Common buttons on the verified 1.1.23 legacy layouts. Standard presets and
# memories retain the shared group names so they use the normal HA controls.
_W_SILVER_MEMORY = {
    "ZG": ("Zero Gravity", 0x45, 0x66),
    "SNORE": ("Anti-Snore", 0x46, 0x69),
    "TV": ("TV", 0x58, 0x64),
    "LOUNGE": ("Lounge", 0x59, 0x65),
    "M1": ("Memory 1", 0x2E, 0x2B),
    "M2": ("Memory 2", 0x2F, 0x2C),
    "HEAD_UP": ("Head up", 0x3D, 0xF8),
}


def _silver_memory(group: str, *, route: str = "L") -> tuple[ControlRow, ControlRow]:
    label, recall, write = _W_SILVER_MEMORY[group]
    return (
        (route, "recall", "memory", group, label, recall, 0),
        (route, "save", "memory", group, label, write, 0),
    )


def _silver_axes(route: str, *axes: tuple[str, int, int]) -> tuple[ControlRow, ...]:
    return tuple(
        (route, way, "motor", group, group, code, wsilver.KEEP_MS)
        for group, up, down in axes
        for way, code in (("up", up), ("down", down))
    )


def _silver_massage() -> tuple[ControlRow, ...]:
    return tuple(
        ("L", "press", "massage", group, label, code, 0)
        for group, label, code in (
            ("HEAD_INTENSITY_INC", "Foot intensity+", 0x4E),
            ("MODE", "Mode", 0x48),
            ("MIN", "10Min", 0x5F),
            ("MIN", "20Min", 0x63),
            ("MIN", "30Min", 0x61),
            ("ALL_OFF", "Massage off", 0x5E),
        )
    )


def _silver_short(model: str) -> Profile:
    # VER2 active surface, with the same control keys and different angle limits.
    back, foot = (35, 30) if model == "4i" else (180, 180)
    fields: dict[str, Field] = {
        "alarmMap2": {"06": [{"code": "2E", "name": "Memory 1"}]},
        "motorMap2": {
            "24": {"codeCall": "01", "name": "Back", "angleRange": {"min": 0, "max": back}},
            "26": {"codeCall": "02", "name": "Foot", "angleRange": {"min": 0, "max": foot}},
        },
        "motorModeMap": {"20": ["01", "02", "03"]},
    }
    extra: tuple[ControlRow, ...] = ()
    if model == "4i":
        fields["massageMap2"] = {
            "01": [{"code": "4C", "name": "Head", "msgRange": {"min": 0, "max": 7}}],
            "02": [{"code": "4E", "name": "Foot", "msgRange": {"min": 0, "max": 7}}],
        }
        extra = (
            ("D", "press", "motor_btn", "UBL", "Light", 0x3C, 0),
            *(("D", *row[1:]) for row in _silver_massage() if row[5] != 0x4E),
        )
    return Profile(
        controls=(
            *_silver_axes("D", ("HEAD", 0x24, 0x25), ("FOOT", 0x26, 0x27)),
            ("D", "press", "motor_btn", "FLAT", "Flat", 0x31, 0),
            *_silver_memory("M1", route="D"),
            *extra,
        ),
        fields=fields,
    )


def _silver_update(catalog: dict[str, Profile]) -> None:
    for model, groups in {"d9rn": ("SNORE", "M1"), "darn": ("TV", "LOUNGE", "M1", "M2")}.items():
        row = catalog[model]
        row["controls"] += tuple(c for group in groups for c in _silver_memory(group))
    catalog["darn"]["controls"] += _silver_massage()

    base = (
        *_silver_axes("L", ("HEAD", 0x24, 0x25), ("FOOT", 0x26, 0x27)),
        ("L", "press", "motor_btn", "FLAT", "Flat", 0x31, 0),
    )
    additions: dict[str, tuple[ControlRow, ...]] = {
        "durn": (
            ("L", "recall", "memory", "POS1", "Position 1", 0x45, 0),
            ("L", "recall", "memory", "POS2", "Position 2", 0x58, 0),
            ("L", "recall", "memory", "POS3", "Position 3", 0x59, 0),
        ),
        "dlrn": (),
        "djrn": _silver_axes("L", ("LUMBAR", 0x41, 0x42)),
        "dkrn": _silver_axes("L", ("LUMBAR", 0x41, 0x42)),
        "elrn": _silver_memory("HEAD_UP"),
        "efrn": (("L", "press", "massage", "MSG3_INTENSITY", "Lumbar intensity+", 0xE0, 0),),
        "e2rn": (("L", "press", "massage", "MUSIC_USB_ON_OFF", "USB music", wsilver.USB_CODE, 0),),
        "enrn": (("L", "press", "massage", "MUSIC_USB_ON_OFF", "USB music", wsilver.USB_CODE, 0),),
        "f2rn": _silver_axes("L", ("MOTOR5", 0x5B, 0x72), ("MOTOR6", 0x5C, 0x74)),
    }
    for model, controls in additions.items():
        special: tuple[ControlRow, ...] = tuple(
            ("L", "press", "motor_btn", group, label, code, 0)
            for group, label, code in wsilver.SPECIAL_TAPS.get(model, ())
        )
        catalog[model] = Profile(controls=(*base, *controls, *special), fields={})
    for model in wsilver.SHORT_MODELS:
        catalog[model] = _silver_short(model)


@cache
def profiles(app: str) -> dict[str, Profile]:
    """Load and validate only the explicitly selected app's catalog, off the event loop."""
    if app not in RUF_RICHMAT_APPS.values():
        raise ValueError(f"Unknown app: {app}")
    catalog = {model: _profile(node) for model, node in load(DATA_DIR, app).entries().items()}
    if app == "wsilver2":
        _silver_update(catalog)
    return catalog


def fields(app: str, model: str) -> dict[str, Field]:
    return profiles(app)[model]["fields"]


def legacy_command_modes(app: str, model_id: str) -> Mapping[str, int]:
    """The legacy motor page's command modes for one receiver, from its single-group map.

    ``11``/``12`` are the Left/Right rows, ``01``-``03`` Mode 1-3 (MotorFrag motorModeMap).
    """
    if app == "ruf" or app not in RUF_RICHMAT_APPS.values():
        return {}
    if (profile := profiles(app).get(model_id)) is None:
        return {}
    mode_map = profile["fields"].get("motorModeMap")
    rows = mode_map.get("2") if isinstance(mode_map, dict) else None
    if rows == ["11", "12"]:
        # Bailey swaps Left and Right on BGRN only.
        return {"left": 1, "right": 0} if (app, model_id) == ("bailey2", "bgrn") else LEFT_RIGHT_MODES
    if rows == ["01", "02", "03"]:
        return NUMBERED_MODES
    return {}
