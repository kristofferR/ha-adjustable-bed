"""NeomotionF command and startup tables generated from the Jiecang profile."""

from datetime import datetime

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import (
    NEOMOTION,
    NEOMOTION_LIGHT_DEFAULT,
    NEOMOTION_LIGHT_FALLBACK,
    massage_command,
    memory_command,
    motion_command,
    preset_command,
)
from scripts.codec_docs._common import _block, _hex, _table

_LAYOUTS = {
    "standard_2": "Two motors",
    "standard_3_neck": "Three motors with neck",
    "standard_3_lumbar": "Three motors with lumbar",
    "standard_3_hi_low": "Three motors with height",
    "standard_3_split_upper": "Three motors with split back",
    "standard_4_legacy": "Standard four motors",
    "standard_4_bilateral": "Divided four motors",
    "split_after_bilateral": "Legacy split with divided four-motor settings",
}


def render() -> str:
    layouts = _table(("Layout", "Axes"), (
        (_LAYOUTS[layout], ", ".join(axis.replace("_", " ") for axis in axes))
        for layout, axes in NEOMOTION.layouts.items()
    ))
    rows = []
    for divided, layout in ((False, "standard_2"), (True, "standard_4_bilateral")):
        axes = NEOMOTION.layouts[layout] if divided else dict.fromkeys(
            axis for key, axes in NEOMOTION.layouts.items() if key != "standard_4_bilateral"
            for axis in axes
        )
        for axis in axes:
            source = layout if divided else next(
                key for key, layout_axes in NEOMOTION.layouts.items() if axis in layout_axes
            )
            for up in (True, False):
                name = axis.replace("_", " ")
                label = f"{name.capitalize()} {'up' if up else 'down'}"
                rows.append((f"Divided: {label}" if divided else label,
                             _hex(motion_command(NEOMOTION, source, axis, up))))
        for preset in ("flat", "zero_g", "anti_snore"):
            label = preset.replace("_", " ").capitalize()
            rows.append((f"Divided: {label}" if divided else label, _hex(preset_command(layout, preset))))

    rgb = NEOMOTION_LIGHT_DEFAULT
    rows.extend((
        ("Yoga", _hex(preset_command("standard_2", "yoga"))),
        ("Preset and movement release", _hex(codec.LONG_RELEASE)),
        ("Light fallback", _hex(NEOMOTION_LIGHT_FALLBACK)),
        ("Short light release", _hex(codec.SHORT_RELEASE)),
        ("Automatic light toggle", _hex(codec.AUTOMATIC_LIGHT_TOGGLE)),
        ("Light power with app defaults", _hex(codec.rgb(rgb.red, rgb.green, rgb.blue, rgb.brightness, rgb.seconds, True))),
        ("RGB picker example", _hex(codec.rgb(17, 34, 51, 25, 300, True))),
        ("Clock example", _hex(codec.clock(datetime(2026, 12, 1, 7, 45, 3)))),
        ("Wake alarm example", _hex(codec.alarm(
            True, (True, False, True, False, False, False, True), 7, 30, "zero_g", 1, 3,
        ))),
        ("FE63 rename to Bed1", _hex(codec.g3_name(b"Bed1"))),
        ("FF06 rename to Bed1", _hex(b"Bed1")),
    ))
    rows.extend(
        (f"Memory {slot} {'save' if save else 'recall'}", _hex(memory_command(NEOMOTION, slot, save=save)))
        for slot in range(1, NEOMOTION.memory_slots + 1) for save in (False, True)
    )
    for layout, zones in (
        ("standard_2", ("back", "legs")),
        ("standard_3_split_upper", ("right",)),
        ("standard_4_bilateral", ("back", "right")),
    ):
        for zone in zones:
            rows.extend(
                (f"{_LAYOUTS[layout]}: {zone} massage level {level}",
                 _hex(massage_command(NEOMOTION, layout, zone, level)))
                for level in range(len(NEOMOTION.massage_levels))
            )
    for divided in (False, True):
        name = "Divided: " if divided else ""
        rows.extend((
            (name + "Massage stop", _hex(codec.massage_stop(bilateral=divided))),
            (name + "Cycle massage mode", _hex(codec.massage_mode(bilateral=divided))),
        ))
    startup = _table(("First / second attempt after data subscription (ms)", "Bytes (hex)"), (
        (f"{first} / {second}", _hex(frame))
        for (first, frame), (second, _) in zip(NEOMOTION.bootstrap[::2], NEOMOTION.bootstrap[1::2], strict=True)
    ))
    timing = _table(("Gesture", "Timing (ms)"), (
        ("Movement refresh", str(NEOMOTION.hold.repeat_ms)),
        ("Movement release offsets", " / ".join(str(offset) for offset, _ in NEOMOTION.hold.releases)),
        ("Preset and memory recall refresh", str(NEOMOTION.recall.repeat_ms)),
        ("Confirmation-backed memory save offsets", " / ".join(
            str(index * NEOMOTION.memory_save.repeat_ms) for index in range(NEOMOTION.memory_save.repeats)
        )),
    ))
    return _block(layouts, _table(("Control / example", "Bytes (hex)"), rows), timing, startup)
