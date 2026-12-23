"""Dream Motion 2.4.3 layout, control and timing tables."""

from datetime import datetime

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import (
    DREAM_MOTION,
    DREAM_MOTION_BRIGHTNESS_REPEATS,
    DREAM_MOTION_DATA_NOTIFY_MS,
    DREAM_MOTION_LAYOUT_CHOICES,
    DREAM_MOTION_RESUME,
    MOTION_LIGHT_TIMERS,
    MOTION_LIGHT_TOGGLE,
    MOTION_NAME_NOTIFY_MS,
    MOTION_RENAME_REPEAT_MS,
    massage_command,
    memory_command,
    motion_command,
    preset_command,
)
from scripts.codec_docs._common import _block, _hex, _table

_NAMES = {
    "head": "neck", "back": "head", "bed_height": "height", "legs": "foot",
    "both_backs": "both heads", "right_back": "right head",
}


def _label(axis: str, axes: tuple[str, ...]) -> str:
    return "left head" if axis == "back" and "right_back" in axes else _NAMES.get(axis, axis)


def render() -> str:
    profile = DREAM_MOTION
    layouts, movement = [], {}
    for layout, axes in profile.layouts.items():
        zones = "left and right" if layout == "standard_3_split_upper" else "head and foot"
        layouts.append((DREAM_MOTION_LAYOUT_CHOICES[layout], ", ".join(_label(axis, axes) for axis in axes), zones))
        for axis in axes:
            frames = tuple(_hex(motion_command(profile, layout, axis, up)) for up in (True, False))
            names = movement.setdefault(frames, [])
            if (name := _label(axis, axes)) not in names:
                names.append(name)
    zones = (
        ("Head, left on Top Split", "standard_2", "back"), ("Foot", "standard_2", "legs"),
        ("Right on Top Split", "standard_3_split_upper", "right"),
    )
    delay, toggle = MOTION_LIGHT_TOGGLE
    controls = (
        *((name.replace("_", " ").capitalize(), preset_command("standard_2", name))
          for name in ("flat", "zero_g", "anti_snore", "yoga")),
        *((f"{action} memory {slot}", memory_command(profile, slot, save=action == "Save"))
          for slot in range(1, profile.memory_slots + 1) for action in ("Recall", "Save")),
        ("Stop massage", codec.massage_stop()), ("Change massage mode", codec.massage_mode()),
        ("Light on, white, full brightness, no timer", codec.rgb(255, 255, 255, 100, 0, True)),
        ("Light toggle", toggle), ("Automatic light toggle", codec.AUTOMATIC_LIGHT_TOGGLE),
        ("Movement release", codec.SHORT_RELEASE),
        ("Clock, 2026-12-23 07:05:09", codec.clock(datetime(2026, 12, 23, 7, 5, 9))),
        ("Alarm, weekdays 07:00, zero g, no massage",
         codec.alarm(True, (True,) * 5 + (False,) * 2, 7, 0, "zero_g", 0, 0)),
        ("FF06 name Bed1", b"Bed1"), ("FE63 name Bed1", codec.g3_name(b"Bed1")),
    )
    (release_ms, _), = profile.hold.releases
    timing = (
        ("Subscribe to data after discovery", str(DREAM_MOTION_DATA_NOTIFY_MS)),
        ("Subscribe to FE63 after data", str(MOTION_NAME_NOTIFY_MS)),
        ("Movement and held Flat repeat", str(profile.hold.repeat_ms)),
        ("Release after the last movement frame", str(release_ms)),
        ("Memory save", ", ".join(str(i * profile.memory_save.repeat_ms) for i in range(profile.memory_save.repeats))),
        ("Light toggle after the light frame", str(delay)),
        ("Brightness frame", ", ".join(str(i * 100) for i in range(DREAM_MOTION_BRIGHTNESS_REPEATS + 1))),
        ("Light timer frame", "0, 100"),
        ("Repeat the Bluetooth name", str(MOTION_RENAME_REPEAT_MS)),
        ("Refresh bed settings", ", ".join(str(offset) for offset, _ in DREAM_MOTION_RESUME)),
    )
    return _block(
        _table(("Layout", "Movement", "Massage"), layouts),
        _table(("Movement", "Up", "Down"), ((", ".join(names).capitalize(), *frames) for frames, names in movement.items())),
        _table(("Massage zone", "Off", "Low", "Medium", "High"), (
            (name, *(_hex(massage_command(profile, layout, zone, n)) for n in range(len(profile.massage_levels))))
            for name, layout, zone in zones
        )),
        _table(("Control or example", "Bytes (hex)"), ((label, _hex(frame)) for label, frame in controls)),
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
