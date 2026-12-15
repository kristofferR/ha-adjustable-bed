"""Render the Reverie Remote app's distinct code paths."""

from custom_components.adjustable_bed.codec import reverie as codec
from custom_components.adjustable_bed.profiles import reverie_remote as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/reverie.md"


def commands() -> str:
    rows = [
        (action.replace("_", " ").capitalize(), _hex(codec.frame((code,))))
        for action, code in (app.MOVEMENT | app.HELD_PRESETS | app.DIRECTIONAL_MASSAGE).items()
    ]
    rows += [
        ("Release massage adjustment", _hex(codec.frame((app.MASSAGE_RELEASE,)))),
        ("Wave 1 after massage stop", _hex(codec.frame((app.WAVES["1"],)))),
        ("Wave 2 after massage stop", _hex(codec.frame((app.WAVES["2"],)))),
        ("Nightlight toggle", _hex(codec.frame(()))),
        ("Nightlight brightness, level 5", _hex(codec.nightlight_brightness(5))),
        ("Nightlight timeout, 5 minutes", _hex(codec.nightlight_timeout(300))),
        ("Disable light timeout", _hex(codec.nightlight_timeout(0))),
    ]
    return _block(_table(("Control", "Example frame"), rows))


def timing() -> str:
    ceiling = app.REVERIE.execution.hold_ceiling_ms
    assert ceiling is not None
    return _block(
        _table(
            ("Home Assistant timing", "Duration"),
            (("Tap", f"{app.REVERIE.tap_ms} ms"), ("Hold ceiling", f"{ceiling / 1000:g} s")),
        )
    )


def signature_commands() -> str:
    from custom_components.adjustable_bed.beds.reverie.controller import ReverieCommands as cmd

    stop = codec.frame(cmd.MOTOR_STOP)
    massage_stop = codec.frame(cmd.STOP_MASSAGE)
    rows = [
        *((key.replace("_", " ").capitalize(), (codec.frame((op,)), stop))
          for key, op in (app.MOVEMENT | app.HELD_PRESETS).items()),
        ("Anti-snore", (codec.frame(cmd.PRESET_ANTI_SNORE),)),
        *((f"{label} memory {slot}", (codec.frame(command),))
          for label, commands in (
              ("Recall", (cmd.PRESET_MEMORY_1, cmd.PRESET_MEMORY_2, cmd.PRESET_MEMORY_3, cmd.PRESET_MEMORY_4)),
              ("Save", (cmd.PROGRAM_MEMORY_1, cmd.PROGRAM_MEMORY_2, cmd.PROGRAM_MEMORY_3, cmd.PROGRAM_MEMORY_4)),
          ) for slot, command in enumerate(commands, 1)),
        ("Back target 25", (codec.frame(cmd.motor_head(25)),)),
        ("Foot target 10", (codec.frame(cmd.motor_feet(10)),)),
        *((key.replace("_", " ").capitalize(), (codec.frame((op,)), codec.frame((app.MASSAGE_RELEASE,))))
          for key, op in app.DIRECTIONAL_MASSAGE.items()),
        ("Head massage level 5", (codec.frame(cmd.massage_head(5)),)),
        ("Foot massage level 5", (codec.frame(cmd.massage_foot(5)),)),
        ("Full body massage", (codec.frame(cmd.massage_foot(10)), codec.frame(cmd.massage_head(10)))),
        ("Stop massage", (massage_stop,)),
        *((f"Wave {pattern}", (massage_stop, codec.frame((op,)))) for pattern, op in app.WAVES.items() if pattern != "off"),
        ("Nightlight toggle", (codec.frame(()),)),
        ("Brightness 5 with timer off", (codec.nightlight_brightness(5), codec.nightlight_timeout(0))),
        ("Light timer, 5 minutes", (codec.nightlight_timeout(app.LIGHT_TIMERS["5 min"]),)),
        (f"Light timer, {app.MAX_LIGHT_MINUTES} minutes", (codec.nightlight_timeout(app.MAX_LIGHT_MINUTES * 60),)),
        ("Flatten and stop massage", (codec.frame(cmd.PRESET_FLAT), massage_stop)),
    ]
    return _block(_table(
        ("Control", "Frames in order"),
        ((label, " → ".join(map(_hex, frames))) for label, frames in rows),
    ))


def signature_timing() -> str:
    ceiling = app.SERTA.execution.hold_ceiling_ms
    assert ceiling is not None
    return _block(_table(("Action", "Time"), (
        ("Lift tap", f"{app.SERTA.tap_ms} ms"),
        ("Hold ceiling", f"{ceiling / 1000:g} s"),
        ("Massage to first lift", f"{app.SERTA_MASSAGE_TO_LIFT_SECONDS} s"),
        ("Back to foot lift", f"{app.SERTA_HEAD_TO_FOOT_SECONDS} s"),
        ("Optional auto-off delay", f"0–{app.SERTA_AUTO_OFF_MAX_SECONDS} s"),
    )))


BLOCKS: list[Block] = [
    (GUIDE, "serta-motion-signature", signature_commands),
    (GUIDE, "serta-motion-signature-timing", signature_timing),
    (GUIDE, "reverie-remote-commands", commands),
    (GUIDE, "reverie-remote-timing", timing),
]
