"""Progressive Sleep's A80 frames, generated from the Jiecang codec."""

from datetime import datetime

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
    zones: tuple[tuple[codec.MassageZone, str], ...] = (("back", "Back"), ("legs", "Leg"))
    massage = tuple(
        (f"{label} massage level {level}", codec.massage(zone, strength, bilateral=True))
        for zone, label in zones
        for level, strength in enumerate(A80.massage_levels[1:], 1)
    )
    rows.extend(
        (label, _hex(command))
        for label, command in (
            ("Movement STOP", A80_STOP),
            ("Memory recall release", codec.LONG_RELEASE),
            ("Toggle under-bed light", codec.light_toggle(codec.BILATERAL)),
            ("Massage stop", codec.massage_stop(bilateral=True)),
            ("Cycle massage mode", codec.massage_mode(bilateral=True)),
            *massage,
            ("Lamp and motor status", A80.bootstrap[0][1]),
            ("Massage status", A80.bootstrap[1][1]),
            ("Clock sync on Sunday", codec.clock(datetime(2026, 12, 6, 7, 8, 9), iso_weekday=True)),
            (
                "Alarm 1, Monday/Wednesday/Sunday at 07:30, zero gravity, massage and light",
                codec.slotted_alarm(
                    1, enabled=True, weekdays=(0, 2, 6), hour=7, minute=30,
                    wake="zero_g", back_level=3, leg_level=2, light=True,
                ),
            ),
            (
                "Alarm 1, once at 07:30, zero gravity, massage and light",
                codec.slotted_alarm(
                    1, enabled=True, hour=7, minute=30, wake="zero_g",
                    back_level=2, leg_level=2, light=True,
                ),
            ),
            ("Clear alarm 5", codec.slotted_alarm(5)),
        )
    )
    return _block(_table(("Control / example", "Bytes (hex)"), rows))
