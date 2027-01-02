"""Render Skye Nightstand's receiver choices and control frames."""

from custom_components.adjustable_bed.beds.reverie.controller import ReverieCommands as cmd
from custom_components.adjustable_bed.beds.reverie.nightstand import (
    ReverieNightstandCommands as direct,
)
from custom_components.adjustable_bed.codec import reverie as codec
from custom_components.adjustable_bed.profiles import skye_nightstand as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/reverie.md"


def receivers() -> str:
    return _block(
        _table(
            ("Exact Bluetooth name", "Usual receiver", "Massage byte per level"),
            (
                (f"`{name}`", "Older 108" if row.old else row.module, str(row.massage_step))
                for name, row in app.RECEIVERS.items()
            ),
        )
    )


def commands() -> str:
    def frame(payload: list[int]) -> str:
        return _hex(codec.frame(payload))

    def write(role: str, value: int | bytes) -> str:
        return f"{role.upper()} {_hex(codec.control_byte(value) if isinstance(value, int) else value)}"

    h, f, third = app.DIRECTIONS
    hp, fp, tp = app.POSITIONS
    zones = (
        ("Head", app.ZONES["head"], cmd.massage_head),
        ("Foot", app.ZONES["foot"], cmd.massage_foot),
    )
    slot = app.FIRST_SLOT
    setting = (25, 10, 4, 5, 3)
    a, b = app.TRAVEL_108.seconds((0, 0), (75, 80))
    massage = a + b + 1.5
    stored = codec.stored_alarm(
        3723, (75, 80), (5, 3), (int(a) + 1, int(massage), int(massage + 0.5))
    )
    rows = [
        ("Back up", frame(cmd.HEAD_UP), write(h, direct.MOTOR_UP)),
        ("Back down", frame(cmd.HEAD_DOWN), write(h, direct.MOTOR_DOWN)),
        ("Legs up", frame(cmd.FOOT_UP), write(f, direct.MOTOR_UP)),
        ("Legs down", frame(cmd.FOOT_DOWN), write(f, direct.MOTOR_DOWN)),
        ("Third motor up", "", write(third, direct.MOTOR_UP)),
        ("Third motor down", "", write(third, direct.MOTOR_DOWN)),
        (
            "Stop movement",
            frame(cmd.MOTOR_STOP),
            "<br>".join(write(role, direct.MOTOR_STOP) for role in app.DIRECTIONS),
        ),
        ("Back to 37%", frame(cmd.motor_head(37)), write(hp, 37)),
        ("Legs to 37%", frame(cmd.motor_feet(37)), write(fp, 37)),
        ("Third motor to 37%", "", write(tp, 37)),
        ("Flat", frame(cmd.PRESET_FLAT), write("10d0", direct.MODE_FLAT)),
        ("Zero gravity", frame(cmd.PRESET_ZERO_G), write("10d0", direct.MODE_ZERO_G)),
        ("Anti-snore", frame(cmd.PRESET_ANTI_SNORE), write("10d0", direct.MODE_ANTI_SNORE)),
        *(
            (f"{name} massage level 5", frame(command(5)), write(role, 5 * app.DIRECT.massage_step))
            for name, role, command in zones
        ),
        *(
            (
                f"{name} step {direction} from level 5",
                frame(command(5 + delta)),
                write(role, app.step(30, up=delta > 0) or 0),
            )
            for name, role, command in zones
            for direction, delta in (("up", 1), ("down", -1))
        ),
        *((f"Wave {wave}", frame([0x40 + wave]), write("1080", wave)) for wave in range(1, 5)),
        (
            "Stop massage",
            frame(cmd.STOP_MASSAGE),
            "<br>".join(write(role, 0) for role in app.ZONES.values()),
        ),
        ("Full body", "Stop massage, then both levels at 5", "Stop massage, then both levels at 5"),
        (
            "Identify, foot up",
            frame([app.IDENTIFY_FOOT]),
            write(app.ZONES["foot"], app.DIRECT.massage_step) + " from zero",
        ),
        (
            "Light toggle",
            frame([0x5B]),
            write("10a0", 0) + " or saved level, initially " + write("10a0", 100),
        ),
        (
            "Brightness from 45 to 44",
            "",
            write("10a0", app.brightness(45, 44)) + "<br>" + write("10a0", app.brightness(42, 44)),
        ),
        ("Read layout", "", write("10e0", codec.variant())),
        *(
            (f"Use {axis}", "", write("10e0", codec.variant(i)))
            for i, axis in enumerate(app.LAYOUTS[:2])
        ),
        (
            "Comfort at 25, 10, 4 with massage 5 and 3",
            "Timed without third motor",
            write("10d0", codec.setting(*setting)),
        ),
        (
            "Alarm in 1:02:03 from flat, 108 at 75 and 80, 110 as above",
            "<br>".join(map(_hex, stored)),
            write("10d0", codec.setting(*setting, slot=slot, seconds=3723))
            + "<br>"
            + write("10c0", codec.arm_alarm(slot, 3723)),
        ),
        ("Clear all alarms", "", write("10c0", codec.CLEAR_ALARMS)),
    ]
    return _block(
        _table(
            ("Control", "108 frame", "110 role and value"),
            ((a, b or "None", c) for a, b, c in rows),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "skye-receivers", receivers),
    (GUIDE, "skye-commands", commands),
]
