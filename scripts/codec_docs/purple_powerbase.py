"""Render the Purple Powerbase app's receivers, bases and frames."""

from custom_components.adjustable_bed.beds.reverie.controller import ReverieCommands as cmd
from custom_components.adjustable_bed.beds.reverie.nightstand import (
    ReverieNightstandCommands as direct,
)
from custom_components.adjustable_bed.codec import reverie as codec
from custom_components.adjustable_bed.profiles import purple_powerbase as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/reverie.md"


def receivers() -> str:
    return _block(_table(
        ("Bluetooth name", "Module", "Massage byte per level"),
        (
            (f"`{name}`", f"{row.module}{', older' if row.old else ''}", str(row.massage_step))
            for name, row in app.RECEIVERS.items()
        ),
    ))


def bases() -> str:
    groups: dict[app.Base, list[str]] = {}
    for name, base in app.BASES.items():
        groups.setdefault(base, []).append(name)
    return _block(_table(
        ("Base", "Third motor (110)", "Massage", "Presets, positions, memories, alarms"),
        (
            (
                ", ".join(names), (base.third_motor or "none").capitalize(),
                "Yes" if base.massage else "No", "Yes" if base.comfort else "Flat only",
            )
            for base, names in groups.items()
        ),
    ))


def commands() -> str:
    def frame(payload: list[int]) -> str:
        return _hex(codec.frame(payload))

    def value(characteristic: str, byte: int) -> str:
        return f"{characteristic} {_hex(bytes((byte,)))}"

    zones = (("Head", "1061", cmd.massage_head), ("Foot", "1060", cmd.massage_foot))
    setting = codec.setting(40, 30, 20, 12, 8)
    stored = codec.setting(40, 30, 20, 12, 8, slot=app.ALARM_FIRST_SLOT, seconds=3725)
    tilts = (("Flat", app.TILT_FLAT), ("Zero gravity", app.TILT_ZERO_G),
             ("Anti-snore", app.TILT_ANTI_SNORE))
    rows = [
        ("Back up", frame(cmd.HEAD_UP), value("1021", direct.MOTOR_UP)),
        ("Back down", frame(cmd.HEAD_DOWN), value("1021", direct.MOTOR_DOWN)),
        ("Legs up", frame(cmd.FOOT_UP), value("1022", direct.MOTOR_UP)),
        ("Legs down", frame(cmd.FOOT_DOWN), value("1022", direct.MOTOR_DOWN)),
        ("Lumbar, pillow or tilt up", "", value("1020", direct.MOTOR_UP)),
        ("Lumbar, pillow or tilt down", "", value("1020", direct.MOTOR_DOWN)),
        ("Stop", frame(cmd.MOTOR_STOP), "<br>".join(
            value(char, direct.MOTOR_STOP) for char in ("1021", "1022", "1020"))),
        ("Back to 50", frame(cmd.motor_head(50)), value("1041", 50)),
        ("Legs to 50", frame(cmd.motor_feet(50)), value("1042", 50)),
        ("Lumbar or pillow to 50", "", value("1040", 50)),
        ("Flat", frame(cmd.PRESET_FLAT), value("10D0", direct.MODE_FLAT)),
        ("Zero gravity", frame(cmd.PRESET_ZERO_G), value("10D0", direct.MODE_ZERO_G)),
        ("Anti-snore", frame(cmd.PRESET_ANTI_SNORE), value("10D0", direct.MODE_ANTI_SNORE)),
        *(
            (f"{name}, Tilt base", f"{frame(cmd.motor_head(tilt.head))}<br>{frame(cmd.motor_feet(tilt.foot))}",
             f"10D0 {_hex(codec.setting(tilt.head, tilt.foot, tilt.third, 0, 0))}")
            for name, tilt in tilts
        ),
        *(
            (f"Recall memory {slot}", frame([0x10 + slot]), value("10D0", direct.memory_preset(slot)))
            for slot in range(1, 5)
        ),
        *(
            (f"Save memory {slot}", frame([0x20 + slot]), value("10D0", direct.store_memory(slot)))
            for slot in range(1, 5)
        ),
        *(
            (f"{name} massage level 5", frame(command(5)), f"{value(char, 20)} or {_hex(bytes((30,)))}")
            for name, char, command in zones
        ),
        ("Full body massage", "<br>".join(frame(command(app.FULL_BODY_LEVEL)) for *_, command in zones),
         "Head, then foot massage level 5"),
        *(
            (f"Wave {wave}", frame([0x40 + wave]), value("1080", wave)) for wave in range(1, 5)
        ),
        ("Stop massage", frame(cmd.STOP_MASSAGE), f"{value('1061', 0)}<br>{value('1060', 0)}"),
        ("Light", f"{frame([0x5B])} (toggle)", f"{value('10A0', direct.LED_ON)} on, {_hex(b'\0')} off"),
        ("Comfort setting: 40, 30, 20, massage 3 and 2", "Position and massage frames in turn",
         f"10D0 {_hex(setting)}"),
        ("Alarm in 1:02:05, the same setting", "<br>".join(
            _hex(row) for row in codec.stored_alarm(3725, (40, 30), (3, 2), (14, 22, 22))),
         f"10D0 {_hex(stored)}<br>10C0 {_hex(codec.arm_alarm(app.ALARM_FIRST_SLOT, 3725))}"),
        ("Clear all alarms", "", f"10C0 {_hex(codec.CLEAR_ALARMS)}"),
    ]
    return _block(_table(
        ("Command", "108 module", "110 module"), ((a, b or "None", c) for a, b, c in rows)
    ))


BLOCKS: list[Block] = [
    (GUIDE, "purple-powerbase-receivers", receivers),
    (GUIDE, "purple-powerbase-bases", bases),
    (GUIDE, "purple-powerbase-commands", commands),
]
