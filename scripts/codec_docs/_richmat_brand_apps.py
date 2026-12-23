"""Nisco Base, Velocity Sleep and 普托米亚: products and frames, rendered from the profile data."""

from datetime import datetime
from itertools import groupby

from custom_components.adjustable_bed.beds.rmcontrol import pages, protocol
from custom_components.adjustable_bed.beds.rmcontrol.apps import MOTORS, control_name
from custom_components.adjustable_bed.beds.rmcontrol.discovery import scan_words
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_NISCO_BASE,
    BED_TYPE_PERDORMIRE,
    BED_TYPE_VELOCITY_SLEEP,
)
from custom_components.adjustable_bed.profiles import richmat_remote_apps as app
from custom_components.adjustable_bed.profiles.richmat_remote_catalog import HOLD, ONCE, TAP
from scripts.codec_docs._common import _block, _hex, _table

GUIDE = "docs/beds/richmat.md"
_APPS = (BED_TYPE_NISCO_BASE, BED_TYPE_VELOCITY_SLEEP, BED_TYPE_PERDORMIRE)
_GESTURES = {HOLD: "held", TAP: "tap", ONCE: "sent once"}
_LIGHT = {"": "", "wheel": "light, up to 15 minutes", "steps": "light, up to 8 hours", "strip": "light strip"}


def _motor(item: str) -> str | None:
    base = item.removesuffix("Up")
    return control_name(item).removesuffix(" up") if base != item and base in MOTORS else None


def products() -> str:
    def rows():
        for key in _APPS:
            for code, label in app.choices(key).items():
                remote, extra = app.products(key)[code], app.pages(key, code)
                controls = app.controls(remote)
                motors = [name for item in controls if (name := _motor(item))]
                recalls = [control_name(item) for item, control in controls.items() if control.save]
                shown = [
                    _LIGHT[remote.light],
                    "speaker" if extra.speaker else "",
                    "sound therapy" if extra.sounds else "",
                    "light therapy" if extra.light_therapy else "",
                    "motor travel" if extra.travel else "",
                    "bed side" if remote.sides > 1 else "",
                ]
                alarms = "" if not remote.alarms else "weekly" if remote.repeat_alarm else "one countdown"
                yield (
                    app.APPS[key].name, label, ", ".join(motors), ", ".join(recalls) or "none",
                    alarms or "none", ", ".join(filter(None, shown)) or "none",
                )

    return _block(_table(("App", "Product", "Motors", "Presets that save", "Alarms", "Pages"), rows()))


def controls() -> str:
    users: dict[tuple[str, str, int, bool], list[str]] = {}
    every = [code for key in _APPS for code in app.products(key)]
    for key in _APPS:
        for code, remote in app.products(key).items():
            for item, control in app.controls(remote).items():
                name = control_name(item)
                users.setdefault((name, control.gesture, control.code, False), []).append(code)
                if control.save:
                    users.setdefault((f"Save {name}", ONCE, control.save, True), []).append(code)

    def used_by(codes: list[str]) -> str:
        rest = [code for code in every if code not in codes]
        text = ", ".join(f"`{code}`" for code in (rest if len(rest) < len(codes) else codes))
        if len(rest) >= len(codes):
            return text
        return f"all except {text}" if rest else "all"

    rows = [
        (name, _GESTURES[gesture], _hex(codec.function(code)), _hex(codec.function(code, single=True)), used_by(codes))
        for (name, gesture, code, _save), codes in sorted(users.items())
    ]
    return _block(_table(("Button", "Gesture", "Framed (left)", "Nordic", "Products"), rows))


def settings() -> str:
    build = codec.record_20_len
    rows = {
        "Greeting": codec.function(0, action="deviceFunctionItemExitLimit"),
        "Clock support": codec.function(1, action="deviceFunctionItemCheckClock"),
        "Light support": codec.function(1, action="deviceFunctionItemCheckLight"),
        "Speaker support": codec.function(1, action="deviceFunctionItemCheckMusic"),
        "Calendar, 2026-12-22 08:09:10": codec.calendar(datetime(2026, 12, 22, 8, 9, 10), build=build),
        "Motor travel": build(1, 2, 0, (0,)),
        **{
            f"Model name, {code}": build(8, 4, 1, app.pages(BED_TYPE_NISCO_BASE, code).model)
            for code in app.products(BED_TYPE_NISCO_BASE)
            if app.pages(BED_TYPE_NISCO_BASE, code).model
        },
        "Light strip on": build(4, 4, 1, (0, 1)),
        "Light strip off": build(4, 4, 1, (0, 0)),
        "Light strip red": build(4, 1, 1, (0, 255, 0, 0)),
        "Light strip on for 480 minutes": build(4, 2, 1, (0, 1, 224)),
        **{
            f"Light strip effect, {effect.replace('_', ' ')}": (
                build(4, 6, 1, (0,)) if pattern is None else build(4, 5, 1, (0, *pattern))
            )
            for effect, pattern in pages._EFFECTS.items()
        },
        **{
            f"Light therapy, {shade}": build(4, 1, 1, (0, *rgb)) for shade, rgb in pages._SHADES.items()
        },
        **{
            f"Sound therapy, {sound.replace('_', ' ')}": build(9, 4, 1, (0, *source))
            for sound, source in pages._SOUNDS.items()
        },
        "Speaker on or off": codec.function(0xD8),
        "USB music on or off, 0.9 seconds after the speaker": codec.function(0xC4),
        "Previous, next": codec.function(0xD2) + codec.function(0xD3),
        "Volume up, down": codec.function(0xD4) + codec.function(0xD5),
        "Play or pause": codec.function(0xD7),
        "Music massage mode": codec.function(0xD6),
        "Music motor shake": codec.function(0x85),
        "Weekly alarm 1, 07:30, zero gravity, Monday to Friday": protocol.build_repeat_alarm(
            protocol.RepeatAlarm(1, 7, 30, 0x45, 0xF9), build=build
        ),
    }
    return _block(_table(("Setting", "Write"), ((name, _hex(frame)) for name, frame in rows.items())))


def names() -> str:
    words = sorted((scan_words(key), app.APPS[key].name) for key in (*_APPS, "position_beds"))
    return _block(
        _table(
            ("App", "Words in the Bluetooth name"),
            (
                (", ".join(name for _, name in group), ", ".join(f"`{word}`" for word in shared))
                for shared, group in groupby(words, key=lambda row: row[0])
            ),
        )
    )


BLOCKS = [
    (GUIDE, "richmat-brand-apps-names", names),
    (GUIDE, "richmat-brand-apps-products", products),
    (GUIDE, "richmat-brand-apps-controls", controls),
    (GUIDE, "richmat-brand-apps-settings", settings),
]
