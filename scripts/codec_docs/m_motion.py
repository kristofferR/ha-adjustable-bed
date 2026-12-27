"""M-Motion Bed: its layouts, keys, alarm and timing on the INNOVA Sleep System codec."""

from datetime import datetime

from custom_components.adjustable_bed.codec import innova_sleep as codec
from custom_components.adjustable_bed.const import BED_TYPE_M_MOTION, get_motor_pulse_defaults
from custom_components.adjustable_bed.profiles import innova_sleep as shared
from custom_components.adjustable_bed.profiles import m_motion as app
from scripts.codec_docs._common import Block, _block, _hex, _table
from scripts.codec_docs.innova_sleep import GUIDE, _key

_AXES = {
    "back": "Back", "feet": "Feet", "back_feet": "Back and feet",
    "head_tilt": "Head tilt", "waist": "Waist",
}
_POSITIONS = {
    "memory_1": "Memory 1 (M1)", "memory_2": "Memory 2 (M2)",
    "memory_3": "Memory 3 (M3 / Lounger)", "zero_g": "Zero gravity (ZG)",
    "tv": "TV", "anti_snore": "Anti-snore",
}
_KEYS = {
    "massage_head_up": "Head massage up", "massage_head_down": "Head massage down",
    "massage_foot_up": "Foot massage up", "massage_foot_down": "Foot massage down",
    "massage_mode": "Massage mode", "massage_off": "Massage off", "light": "Toggle light",
}


def motors() -> str:
    rows: dict[str, tuple[list[str], tuple[int, int]]] = {}
    for layout, bed in app.LAYOUTS.items():
        for axis, pair in bed.motors.items():
            rows.setdefault(axis, ([], pair))[0].append(layout)
    return _block(_table(("Motor", "Layouts", "Up", "Down"), (
        (_AXES[axis], ", ".join(layouts), _key(up), _key(down))
        for axis, (layouts, (up, down)) in rows.items()
    )))


def keys() -> str:
    bed = app.LAYOUTS["1"]
    controls = bed.controls()
    return _block(_table(("Action", "Press", "Save"), (
        *(
            (label, _key(bed.positions()[name].recall), _key(bed.positions()[name].save))
            for name, label in _POSITIONS.items()
        ),
        ("Flat", _key(controls["flat"].opcode), "None"),
        ("SET", "Sent first in a save", _key(shared.SETTINGS)),
        *((label, _key(controls[name].opcode), "None") for name, label in _KEYS.items()),
        ("Stop", _key(codec.STOP), "None"),
    )))


def alarm() -> str:
    return _block(_table(("Action", "Frame"), (
        ("Alarm 07:30 Monday to Friday, zero gravity and head massage",
         _hex(codec.alarm(7, 30, 0xBE, 0x11))),
        ("Clock, Sunday 2026-12-27 21:05:09, counter at 1",
         _hex(codec.clock(datetime(2026, 12, 27, 21, 5, 9), 1))),
    )))


def timing() -> str:
    count, _ = get_motor_pulse_defaults(BED_TYPE_M_MOTION, None)
    save_ms = (app.SAVE_FRAMES - 1) * app.REFRESH_MS
    return _block(_table(("Event", "Timing"), (
        ("Held key", f"At once, then every {app.REFRESH_MS} ms"),
        ("Release of any key", f"One Stop frame, {app.RELEASE_MS} ms after the key is let go"),
        ("Movement from a Home Assistant tap", f"{count} frames"),
        ("Flat and stored positions from a Home Assistant press",
         f"Up to {shared.PRESET_PRESS_MS // 1000} s, or until Stop"),
        ("Save", f"{shared.SETTINGS_FRAMES} SET frames, then the save key for {save_ms / 1000:g} s"),
        ("Alarm",
         f"Clock, alarm {app.ALARM_STEP_MS} ms later, read back {app.ALARM_READ_MS} ms after that"),
    )))


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "m-motion-motors", motors),
    (GUIDE, "m-motion-keys", keys),
    (GUIDE, "m-motion-alarm", alarm),
    (GUIDE, "m-motion-timing", timing),
)
