"""Vitapur RisePro layout, control and timing tables."""

from collections.abc import Mapping
from datetime import datetime

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import (
    MOTION_LIGHT_TIMERS,
    MOTION_NAME_NOTIFY_MS,
    MOTION_RENAME_REPEAT_MS,
    NEOMOTION_LIGHT_FALLBACK,
    VITAPUR,
    VITAPUR_DATA_NOTIFY_MS,
    VITAPUR_LAYOUT_CHOICES,
    VITAPUR_RESUME,
    VITAPUR_SLEEP,
    VITAPUR_WAKE_UP,
    JiecangProfile,
    Layout,
    is_bilateral,
    massage_command,
    massage_zones,
    memory_command,
    motion_command,
    preset_command,
)
from scripts.codec_docs._common import _block, _hex, _table

_NAMES = {"head": "neck", "back": "head", "bed_height": "height", "legs": "foot"}
_SPLIT_NAMES = {"back": "left head", "both_backs": "both heads", "right_back": "right head"}
_DIVIDED_NAMES = {"legs": "left foot", "both_legs": "both feet", "right_legs": "right foot"}
_PRESETS = ("flat", "zero_g", "anti_snore")


def _label(axis: str, axes: tuple[str, ...]) -> str:
    names = _NAMES | (_SPLIT_NAMES if "right_back" in axes else {}) | (_DIVIDED_NAMES if "right_legs" in axes else {})
    return names.get(axis, axis)


def layout_tables(profile: JiecangProfile, choices: Mapping[Layout, str], divided_label: str) -> tuple[list[str], ...]:
    """Layout, movement and massage tables of an app whose owner picks one of the seven layouts."""
    layouts, movement, massage = [], {}, {}
    for layout, axes in profile.layouts.items():
        divided = is_bilateral(layout)
        zones = massage_zones(layout)
        sides = "left and right" if "right" in zones else "head and foot"
        layouts.append((choices[layout], ", ".join(_label(axis, axes) for axis in axes), sides))
        for axis in axes:
            up, down = (_hex(motion_command(profile, layout, axis, direction)) for direction in (True, False))
            names = movement.setdefault((up, down, divided), [])
            if (name := _label(axis, axes)) not in names:
                names.append(name)
        for zone in ("back", "right" if "right" in zones else "legs"):
            row = tuple(_hex(massage_command(profile, layout, zone, n)) for n in range(len(profile.massage_levels)))
            names = massage.setdefault((row, divided), [])
            name = ("left" if zone == "back" else "right") if "right" in zones else ("head" if zone == "back" else "foot")
            if name not in names:
                names.append(name)
    form = {False: "`01`", True: "`00 00`"}
    return (
        _table(("Layout", "Movement", "Massage"), layouts),
        _table(("Movement", "Payload", "Up", "Down"), (
            (", ".join(names).capitalize(), form[divided], up, down) for (up, down, divided), names in movement.items()
        )),
        _table(("Massage zone", "Off", "Low", "Medium", "High"), (
            (f"{', '.join(names).capitalize()}{f' ({divided_label})' if divided else ''}", *row)
            for (row, divided), names in massage.items()
        )),
    )


def render() -> str:
    profile = VITAPUR
    controls = [
        *((preset.replace("_", " ").capitalize(), _hex(preset_command("standard_2", preset)),
           _hex(preset_command("standard_4_bilateral", preset))) for preset in _PRESETS),
        *((label, _hex(frame), "same") for label, frame in (
            ("Yoga", preset_command("standard_2", "yoga")),
            *((f"{action} memory {slot}", memory_command(profile, slot, save=action == "Save"))
              for slot in (1, 2) for action in ("Recall", "Save")),
        )),
        ("Sleep", _hex(VITAPUR_SLEEP), "not offered"), ("Wake up", _hex(VITAPUR_WAKE_UP), "not offered"),
        ("Stop massage", _hex(codec.massage_stop()), _hex(codec.massage_stop(bilateral=True))),
        ("Change massage mode", _hex(codec.massage_mode()), _hex(codec.massage_mode(bilateral=True))),
        *((label, _hex(frame), "same") for label, frame in (
            ("Light on, white, full brightness, no timer", codec.rgb(255, 255, 255, 100, 0, True)),
            ("Light toggle", NEOMOTION_LIGHT_FALLBACK),
            ("Short release", codec.SHORT_RELEASE), ("Long release", codec.LONG_RELEASE),
        )),
        ("Automatic light toggle", _hex(codec.AUTOMATIC_LIGHT_TOGGLE), "not offered"),
        ("Clock, 2026-12-22 21:05:09", _hex(codec.clock(datetime(2026, 12, 22, 21, 5, 9))), "same"),
        ("Alarm, weekdays 06:30, wake up, massage off and high",
         _hex(codec.alarm_for_code(True, (True,) * 5 + (False,) * 2, 6, 30, profile.wake_codes["wake_up"], 0, 3)),
         "same"),
        ("FF06 name Bed1", _hex(b"Bed1"), "same"), ("FE63 name Bed1", _hex(codec.g3_name(b"Bed1")), "same"),
    ]
    releases = ", then ".join(
        f"{'short' if frame == codec.SHORT_RELEASE else 'long'} at {offset}" for offset, frame in profile.hold.releases
    )
    timing = (
        ("Subscribe to data after discovery", str(VITAPUR_DATA_NOTIFY_MS)),
        ("Subscribe to FE63 after data", str(MOTION_NAME_NOTIFY_MS)),
        ("Movement and held Flat repeat", str(profile.hold.repeat_ms)),
        ("Release after the last movement frame", releases),
        ("Long release after a preset, memory or Flat tap", str(profile.recall.release_after_ms)),
        ("Memory save", ", ".join(str(i * profile.memory_save.repeat_ms) for i in range(profile.memory_save.repeats))),
        ("Repeat the Bluetooth name", str(MOTION_RENAME_REPEAT_MS)),
        ("Refresh bed settings", ", ".join(str(offset) for offset, _ in VITAPUR_RESUME)),
    )
    return _block(
        *layout_tables(profile, VITAPUR_LAYOUT_CHOICES, "4 motors, new type"),
        _table(("Control or example", "Bytes (hex)", "4 motors, new type"), controls),
        "Wake positions are " + ", ".join(
            f"{name.replace('_', ' ')} `{code:02X}`"
            for name, code in sorted(profile.wake_codes.items(), key=lambda item: item[1])
        ) + ". Light timers in minutes are " + ", ".join(str(t // 60) for t in MOTION_LIGHT_TIMERS) + ".",
        _table(("Gesture", "Milliseconds"), timing),
        _table(("First and second send after subscribing (ms)", "Startup query"), (
            (f"{first}, {second}", _hex(frame))
            for (first, frame), (second, _) in zip(profile.bootstrap[::2], profile.bootstrap[1::2], strict=True)
        )),
    )
