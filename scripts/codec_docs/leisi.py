"""Generate the Leisi guide's layout, command and timing tables."""

from datetime import time

from custom_components.adjustable_bed.codec import leisi as codec
from custom_components.adjustable_bed.profiles import leisi as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/leisi.md"
_MOTORS = {"back": "Back", "legs": "Legs", "lumbar": "Lumbar"}


def bed_types() -> dict[str, tuple[str, ...]]:
    return dict.fromkeys(app.LAYOUTS, ("leisi",))


def layouts() -> str:
    names = {layout: name.replace("*", "???") for name, layout in app.NAMES.items()}
    return _block(_table(("Bluetooth name", "Motors", "Sides"), [
        (
            f"`{names[key]}…`" + (", or any other" if key == "standard" else ""),
            ", ".join(_MOTORS[motor] for motor in layout.motors),
            "Left, right or the whole bed" if layout.two_sided else "One",
        )
        for key, layout in app.LAYOUTS.items()
    ]))


def motion() -> str:
    return _block(_table(("Control", "Up", "Down"), [
        (name, _hex(app.MOVEMENTS[f"{motor}_up"]), _hex(app.MOVEMENTS[f"{motor}_down"]))
        for motor, name in _MOTORS.items()
    ]))


def presets() -> str:
    shared = [
        ("Flat", "一键放平", app.FLAT),
        ("Zero gravity", "零重力", app.ZERO_GRAVITY),
        ("Anti-snore", "止鼾睡姿", app.ANTI_SNORE),
    ]
    rows = [*shared, *((preset.label, preset.app_label, preset.opcode) for preset in app.PRESETS)]
    return _block(_table(("Button", "Name in the app", "Frame"), [
        (label, name, _hex(codec.control(opcode))) for label, name, opcode in rows
    ]))


def massage() -> str:
    return _block(_table(("Zone", "Off", "Level 1", "Level 2", "Level 3"), [
        (_MOTORS[zone], *(_hex(codec.control(key)) for key in keys))
        for zone, keys in app.MASSAGE.items()
    ]))


def light_and_sides() -> str:
    names = {"both": "Select the whole bed", "left": "Select the left side", "right": "Select the right side"}
    return _block(_table(("Action", "Frame"), [
        ("Light on", _hex(codec.control(app.LIGHT[True]))),
        ("Light off", _hex(codec.control(app.LIGHT[False]))),
        *((names[side], _hex(codec.control(key))) for side, key in app.SELECT_SIDE.items()),
    ]))


def times() -> str:
    now = time(23, 59, 8)
    return _block(_table(("Example", "Frame"), [
        ("Wake up at 07:30, saved at 23:59:08",
         _hex(codec.timer(codec.WAKE, now, time(7, 30), enabled=True))),
        ("Lie flat at 22:15, saved at 23:59:08",
         _hex(codec.timer(codec.SLEEP, now, time(22, 15), enabled=True))),
        ("Snore response from 22:00 to 06:30, high sensitivity",
         _hex(codec.snore_response(
             time(22), time(6, 30), enabled=True, sensitivity=app.SNORE_SENSITIVITY["high"]
         ))),
        ("The same hours turned off, medium sensitivity",
         _hex(codec.snore_response(
             time(22), time(6, 30), enabled=False, sensitivity=app.SNORE_SENSITIVITY["medium"]
         ))),
    ]))


def release() -> str:
    assert app.EXECUTION.hold_ceiling_ms is not None
    return _block(_table(("Press", "Movement frames", "Ends after", "Release"), [
        ("Tap", "One", f"{app.TAP_MS / 1000:g} s", f"STOP, {_hex(codec.STOP)}"),
        ("Hold", "One", f"Release, or {app.EXECUTION.hold_ceiling_ms / 1000:g} s",
         f"STOP, {_hex(codec.STOP)}"),
        ("Preset", "One", "The bed ends it", "None. **Stop** ends it early"),
    ]))


BLOCKS: list[Block] = [
    (GUIDE, f"leisi-{render.__name__.replace('_', '-')}", render)
    for render in (layouts, motion, presets, massage, light_and_sides, times, release)
]
