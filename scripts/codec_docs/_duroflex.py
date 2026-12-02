"""Duroflex Wave Standard commands generated from the Jiecang profile."""

from custom_components.adjustable_bed.codec.jiecang import Preset
from custom_components.adjustable_bed.profiles.jiecang import (
    DUROFLEX_STANDARD,
    DUROFLEX_WAVE,
    memory_command,
    motion_command,
    preset_command,
)
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    presets: tuple[tuple[Preset, str], ...] = (
        ("flat", "Flat"), ("zero_g", "Zero gravity"), ("anti_snore", "Anti-snore"),
    )
    rows = [
        (f"{axis.capitalize()} {'up' if up else 'down'}",
         _hex(motion_command(DUROFLEX_WAVE, DUROFLEX_STANDARD, axis, up)))
        for axis in DUROFLEX_WAVE.layouts[DUROFLEX_STANDARD] for up in (True, False)
    ]
    rows.extend((label, _hex(preset_command(DUROFLEX_STANDARD, preset))) for preset, label in presets)
    rows.extend(
        (f"Memory {slot} {'save' if save else 'recall'}",
         _hex(memory_command(DUROFLEX_WAVE, slot, save=save)))
        for slot in range(1, DUROFLEX_WAVE.memory_slots + 1) for save in (False, True)
    )
    rows.append(("Release / STOP", _hex(DUROFLEX_WAVE.hold.releases[0][1])))
    rows.extend(
        (f"Startup query at {first}/{second} ms", _hex(frame))
        for (first, frame), (second, _) in zip(
            DUROFLEX_WAVE.bootstrap[::2], DUROFLEX_WAVE.bootstrap[1::2], strict=True,
        )
    )
    return _block(_table(("Control", "Bytes (hex)"), rows))
