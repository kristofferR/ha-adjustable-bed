"""Duroflex Wave commands generated from the Jiecang profile."""

from custom_components.adjustable_bed.codec.jiecang import (
    Preset,
    light_toggle,
    massage,
    massage_mode,
    massage_stop,
    motion,
)
from custom_components.adjustable_bed.profiles.jiecang import (
    DUROFLEX_LAYOUT_CHOICES,
    DUROFLEX_STANDARD,
    DUROFLEX_WAVE,
    memory_command,
    preset_command,
)
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    presets: tuple[tuple[Preset, str], ...] = (
        ("flat", "Flat"), ("zero_g", "Zero gravity"), ("anti_snore", "Anti-snore"),
    )
    axes = dict.fromkeys(axis for axes in DUROFLEX_WAVE.layouts.values() for axis in axes)
    rows = [
        (f"{axis.replace('_', ' ').capitalize()} {'up' if up else 'down'}", _hex(motion(axis, up)))
        for axis in axes for up in (True, False)
    ]
    rows.extend((label, _hex(preset_command(DUROFLEX_STANDARD, preset))) for preset, label in presets)
    rows.extend(
        (f"Memory {slot} {'save' if save else 'recall'}",
         _hex(memory_command(DUROFLEX_WAVE, slot, save=save)))
        for slot in range(1, DUROFLEX_WAVE.memory_slots + 1) for save in (False, True)
    )
    rows.append(("Release / STOP", _hex(DUROFLEX_WAVE.hold.releases[0][1])))
    rows.extend((
        ("Toggle under-bed light", _hex(light_toggle())),
        ("Cycle massage mode", _hex(massage_mode())),
        ("Stop massage", _hex(massage_stop())),
    ))
    rows.extend(
        (f"Startup query at {first}/{second} ms", _hex(frame))
        for (first, frame), (second, _) in zip(
            DUROFLEX_WAVE.bootstrap[::2], DUROFLEX_WAVE.bootstrap[1::2], strict=True,
        )
    )
    return _block(
        _table(("Layout", "Motor controls"), (
            (DUROFLEX_LAYOUT_CHOICES[layout], ", ".join(axes))
            for layout, axes in DUROFLEX_WAVE.layouts.items()
        )),
        _table(("Control", "Bytes (hex)"), rows),
        _table(("Massage intensity", "Back / left back", "Legs", "Right back"), (
            (str(index), _hex(massage("back", level)), _hex(massage("legs", level)), _hex(massage("right", level)))
            for index, level in enumerate(DUROFLEX_WAVE.massage_levels)
        )),
    )
