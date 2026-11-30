"""Progressive Sleep's A80 frames, generated from the Jiecang codec."""

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import A80, A80_STOP, memory_command
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    presets: tuple[tuple[codec.Preset, str], ...] = (
        ("flat", "Flat"),
        ("zero_g", "Zero gravity"),
        ("anti_snore", "Anti-snore"),
    )
    rows = [
        (f"{axis} {'up' if up else 'down'}", _hex(codec.motion(axis, up, codec.BILATERAL)))
        for axis in A80.layouts["standard_3_neck"]
        for up in (True, False)
    ]
    rows.extend(
        (label, _hex(codec.preset(preset, codec.BILATERAL)))
        for preset, label in presets
    )
    rows.extend(
        (
            f"Memory {slot} {'save' if save else 'recall'}",
            _hex(memory_command(A80, slot, save=save)),
        )
        for slot in range(1, A80.memory_slots + 1)
        for save in (True, False)
    )
    rows.extend(
        (label, _hex(command))
        for label, command in (
            ("Movement STOP", A80_STOP),
            ("Memory recall release", codec.LONG_RELEASE),
            ("Massage stop", codec.massage_stop(bilateral=True)),
            ("Cycle massage mode", codec.massage_mode(bilateral=True)),
            ("Back massage (lowest)", codec.massage("back", A80.massage_levels[1], bilateral=True)),
            ("Leg massage (lowest)", codec.massage("legs", A80.massage_levels[1], bilateral=True)),
            ("Lamp and motor status", A80.bootstrap[0][1]),
            ("Massage status", A80.bootstrap[1][1]),
        )
    )
    return _block(_table(("Control / example", "Bytes (hex)"), rows))
