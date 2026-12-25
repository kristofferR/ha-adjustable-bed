"""CHEERS Smart Butler receiver roles, wired controls and timing."""

from custom_components.adjustable_bed.codec import ascii_io, relax_motion
from custom_components.adjustable_bed.profiles import cheers_smart_butler as app

from ._common import _block, _hex, _table

MOTOR_GUIDE = "docs/beds/relax-motion.md"
MATTRESS_GUIDE = "docs/beds/cheers-smart-butler.md"


def roles(product: str) -> str:
    profile = app.profile(product)
    assert profile is not None
    notify = "Notify or indicate (optional)" if product == app.MATTRESS else "Notify or indicate"
    return _block(
        _table(
            ("Role", "UUID"),
            (("Service", profile.service), ("Writer", profile.writer), (notify, profile.notifier)),
        )
    )


def motor_roles() -> str:
    return roles("32")


def mattress_roles() -> str:
    return roles(app.MATTRESS)


def motor_commands() -> str:
    old = relax_motion.p1
    normal = relax_motion.normal
    rows = [
        ("P1", f"{axis.replace('_', ' ')} {direction}", _hex(old(1, 1, command)))
        for axis, commands in app.P1_MOVES.items()
        for direction, command in zip(("up", "down"), commands, strict=True)
    ]
    rows.extend(
        ("P2", f"{axis} {direction}", _hex(normal(command)))
        for axis, commands in app.P2_MOVES.items()
        for direction, command in zip(("up", "down"), commands, strict=True)
    )
    rows.extend(
        ("P1", name.replace("_", " "), _hex(old(1, 1, cmd))) for name, cmd in app.P1_PRESETS.items()
    )
    rows.extend(
        ("P2", name.replace("_", " "), _hex(normal(cmd))) for name, cmd in app.P2_PRESETS.items()
    )
    rows.extend(
        ("P1", f"memory {slot} {kind}", _hex(old(1, 1, command)))
        for kind, commands in (("recall", app.P1_RECALL), ("save", app.P1_SAVE))
        for slot, command in enumerate(commands, 1)
    )
    rows.extend(
        ("P2", f"memory {slot} recall", _hex(normal(command)))
        for slot, command in enumerate(app.P2_RECALL, 1)
    )
    rows.extend(
        ("P2", f"memory {slot} save", _hex(relax_motion.extra(app.P2_SAVE_COMMAND, tag)))
        for slot, tag in enumerate(app.P2_SAVE_TAGS, 1)
    )
    rows.extend(
        ("P1", f"{zone} massage mode {mode}", _hex(old(1, 1, command)))
        for zone, commands in app.MASSAGE.items()
        for mode, command in enumerate(commands, 1)
    )
    rows.extend(
        ("P1", f"{zone} massage off (separate controls)", _hex(old(1, 1, command)))
        for zone, command in app.MASSAGE_STOP.items()
    )
    rows.extend(
        ("P1", f"rhythm massage {mode}", _hex(old(1, 1, cmd)))
        for mode, cmd in enumerate(app.RHYTHM, 1)
    )
    rows.extend(
        [
            ("P1", "all massage off", _hex(old(1, 1, app.MASSAGE_ALL_OFF))),
            ("P1", "light brightness 128", _hex(old(1, 1, app.LIGHT_ON, 0xFFFFFF80))),
            ("P1", "light off", _hex(old(1, 1, app.LIGHT_OFF))),
            ("P1", "sensing light timeout 10 s", _hex(old(1, 3, app.LIGHT_TIMEOUT, 10))),
            ("P1", "global STOP", _hex(old(1, 1, app.P1_STOP))),
            ("P2", "global STOP", _hex(normal(app.P2_STOP))),
            ("P1 / P2", "sleep-capability query", _hex(old(1, 2, app.QUERY))),
        ]
    )
    return _block(_table(("Format", "Command", "Bytes (sequence 1 for P1)"), rows))


def motor_timing() -> str:
    return _block(
        _table(
            ("Route", "First held movement", "Repeat interval", "Maximum motion window", "Tap"),
            (
                (
                    "P1",
                    f"{app.DISPATCH_S:g} s",
                    "Single write",
                    f"{(app.LATCHED.hold_ceiling_ms or 0) / 1000:g} s",
                    f"{app.TAP_MS} ms",
                ),
                (
                    "P2",
                    f"{app.REFRESH_S * 1000:g} ms",
                    f"{app.REFRESH_S * 1000:g} ms",
                    f"{(app.STREAM_HOLD.hold_ceiling_ms or 0) / 1000:g} s",
                    f"{app.TAP_MS} ms",
                ),
            ),
        )
    )


def mattress_commands() -> str:
    rows = [("Initialize", _hex(ascii_io.initialize()))]
    rows.extend(
        (f"{label} {edge}", _hex(ascii_io.output(direction, active=active)))
        for direction, label in (("up", "Raise"), ("down", "Lower"))
        for active, edge in ((True, "press"), (False, "release"))
    )
    return _block(_table(("Command", "Bytes"), rows))


def mattress_timing() -> str:
    return _block(
        _table(
            ("Initializer delay", "Press", "Tap duration", "Maximum motion window"),
            (
                (
                    f"{app.INIT_DELAY_S:g} s",
                    "One write",
                    f"{app.TAP_MS} ms",
                    f"{(app.LATCHED.hold_ceiling_ms or 0) / 1000:g} s",
                ),
            ),
        )
    )


BLOCKS = [
    (MOTOR_GUIDE, "cheers-smart-butler-motor-roles", motor_roles),
    (MOTOR_GUIDE, "cheers-smart-butler-motor-controls", motor_commands),
    (MOTOR_GUIDE, "cheers-smart-butler-motor-timing", motor_timing),
    (MATTRESS_GUIDE, "cheers-smart-butler-mattress-roles", mattress_roles),
    (MATTRESS_GUIDE, "cheers-smart-butler-mattress-controls", mattress_commands),
    (MATTRESS_GUIDE, "cheers-smart-butler-mattress-timing", mattress_timing),
]
