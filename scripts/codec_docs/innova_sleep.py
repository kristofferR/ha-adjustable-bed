"""INNOVA Sleep System: its transport, bed types, keys, alarm and timing."""

from datetime import datetime

from custom_components.adjustable_bed.codec import innova_sleep as codec
from custom_components.adjustable_bed.const import BED_TYPE_INNOVA_SLEEP, get_motor_pulse_defaults
from custom_components.adjustable_bed.profiles import innova_sleep as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/innova-sleep-system.md"
_AXES = {
    "head_tilt": "Head tilt", "back": "Back", "lumbar": "Lumbar", "feet": "Feet",
    "bed_tilt": "Bed tilt", "back_left": "Left back", "back_right": "Right back",
}


def _key(opcode: int) -> str:
    return _hex(codec.key(opcode, 0))


def transport() -> str:
    return _block(_table(("Role", "UUID"), (
        ("Service", f"`{codec.SERVICE}`"),
        ("Write", f"`{codec.WRITE}`"),
        ("Notify", f"`{codec.NOTIFY}`"),
    )))


def bed_types() -> str:
    return _block(_table(
        ("Bed type", "Motors", "Memories", "Massage zones", "Other keys"),
        (
            (
                name,
                ", ".join(_AXES[axis] for axis in bed.motors),
                str(len(bed.memories)),
                " and ".join(bed.massage_zones),
                "+, -, 30 min, 60 min" if bed.extras else "None",
            )
            for name, bed in app.BED_TYPES.items()
        ),
    ))


def motors() -> str:
    rows: dict[tuple[str, int, int], list[str]] = {}
    for name, bed in app.BED_TYPES.items():
        for axis, (up, down) in bed.motors.items():
            rows.setdefault((_AXES[axis], up, down), []).append(name)
    return _block(_table(
        ("Motor", "Bed types", "Up", "Down"),
        (
            (axis, "All" if len(names) == len(app.BED_TYPES) else ", ".join(names), _key(up), _key(down))
            for (axis, up, down), names in rows.items()
        ),
    ))


def presets() -> str:
    most = max(app.BED_TYPES.values(), key=lambda bed: len(bed.memories))
    return _block(
        _table(("Action", "Recall", "Save"), (
            ("Flat", _key(most.controls()["flat"].opcode), "None"),
            *(
                (
                    f"Memory {slot}" + (" (M5W only)" if slot > 3 else ""),
                    _key(memory.recall), _key(memory.save),
                )
                for slot, memory in enumerate(most.memories, 1)
            ),
            ("Settings", "Sent first in a save", _key(app.SETTINGS)),
        )),
    )


def massage() -> str:
    controls = app.BED_TYPES["M5W"].controls()
    return _block(_table(("Action", "On M9LR", "Frame"), (
        ("Head up / down", "Left up / down",
         f"{_key(controls['massage_head_up'].opcode)} / {_key(controls['massage_head_down'].opcode)}"),
        ("Foot up / down", "Right up / down",
         f"{_key(controls['massage_foot_up'].opcode)} / {_key(controls['massage_foot_down'].opcode)}"),
        ("Massage wave", "Same", _key(app.MASSAGE_WAVE)),
        ("Massage off", "Same", _key(app.MASSAGE_OFF)),
        ("Toggle light", "Same", _key(controls["light"].opcode)),
        ("Stop", "Same", _key(codec.STOP)),
    )))


def extras() -> str:
    return _block(_table(("App label", "Home Assistant", "Hold control", "Frame"), (
        (sign, label, f"`{key}`", _key(opcode))
        for sign, (key, (label, opcode)) in zip(
            ("+", "-", "30 min", "60 min"), app.BED_TYPES["M9RB"].extras.items(), strict=True
        )
    )))


def alarm() -> str:
    return _block(_table(("Action", "Frame"), (
        ("Read the alarm", _hex(codec.ALARM_QUERY)),
        ("Alarm 07:30 Monday to Friday, memory 1 and both massage zones",
         _hex(codec.alarm(7, 30, 0xBE, 0x31))),
        ("Alarm off", _hex(codec.ALARM_OFF)),
        ("Clock, Wednesday 2026-12-23 00:28:31",
         _hex(codec.clock(datetime(2026, 12, 23, 0, 28, 31)))),
    )))


def timing() -> str:
    count, _ = get_motor_pulse_defaults(BED_TYPE_INNOVA_SLEEP, None)
    save_ms = app.SAVE_FRAMES * app.REFRESH_MS
    release = f"{app.RELEASE_MS} and {app.RELEASE_MS + app.STOP_REPEAT_MS} ms after the key is let go"
    return _block(_table(("Event", "Timing"), (
        ("Held key", f"At once, then every {app.REFRESH_MS} ms"),
        ("Release of a motor, Flat, the light or an M9RB panel key", f"Two Stop frames, {release}"),
        ("Release of a memory, save or massage key", f"One Stop frame, {release}"),
        ("Movement from a Home Assistant tap", f"{count} frames"),
        ("Flat and memory from a Home Assistant press", f"Up to {app.PRESET_PRESS_MS // 1000} s, or until Stop"),
        ("Save", f"{app.SETTINGS_FRAMES} settings frames, then the save key for {save_ms / 1000:g} s"),
        ("Alarm", f"Clock, alarm and read back, {app.ALARM_STEP_MS} ms apart"),
    )))


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "innova-sleep-transport", transport),
    (GUIDE, "innova-sleep-bed-types", bed_types),
    (GUIDE, "innova-sleep-motors", motors),
    (GUIDE, "innova-sleep-presets", presets),
    (GUIDE, "innova-sleep-massage", massage),
    (GUIDE, "innova-sleep-extras", extras),
    (GUIDE, "innova-sleep-alarm", alarm),
    (GUIDE, "innova-sleep-timing", timing),
)
