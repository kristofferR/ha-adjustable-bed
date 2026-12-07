"""FLEXX LINK model and command tables from the Richmat profiles."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from custom_components.adjustable_bed.beds.dreamsense import protocol
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import flexx_link as p
from custom_components.adjustable_bed.profiles.dreamsense import (
    EXPIRY_MS,
    PROBE_MS,
    TICK_MS,
    Action,
)
from custom_components.adjustable_bed.profiles.flexx_motion import IO_TIMEOUT_S
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    actions: dict[Action, list[str]] = defaultdict(list)
    for variant, profile in p.PROFILES.items():
        for action in profile.controls:
            actions[action].append(variant)
    commands = []
    for action, models in actions.items():
        gesture = (
            "Hold and release" if action.held else "Tap and release" if action.release else "Tap"
        )
        commands.append((models, action.label, action.code, gesture))
        if action.save is not None:
            commands.append((models, f"Save {action.label}", action.save, "Tap"))
    clock = datetime(2024, 1, 1, 1, tzinfo=timezone(timedelta(hours=1)))
    time_wire, date_wire = codec.time_sync(clock, build=codec.record_20_len)
    countdown_low, countdown_high = codec.countdown(390, 0x45)
    return _block(
        _table(
            ("Service", "Write characteristic", "Action encoding"),
            (
                (
                    f"`{route.service_uuid}`",
                    f"`{route.write_uuid}`",
                    "One byte" if route.single else "Framed",
                )
                for route in (codec.TRANSPORTS[transport] for transport in p.TRANSPORTS)
            ),
        ),
        _table(
            ("Control", "Model", "Nordic", "Framed left", "Framed right", "Gesture"),
            (
                (
                    label,
                    ", ".join(models),
                    _hex(codec.function(opcode, single=True))
                    if any(m != "QSRN-SH" for m in models)
                    else "",
                    _hex(codec.function(opcode)),
                    _hex(codec.function(opcode, 1)) if "QSRN-SH" in models else "",
                    gesture,
                )
                for models, label, opcode, gesture in commands
            ),
        ),
        _table(
            ("QSRN music page button", "Nordic", "Framed default side"),
            (
                (label, _hex(codec.function(opcode, single=True)), _hex(codec.function(opcode)))
                for label, opcode in (("Vibration mode", 0xD6), *p.MUSIC_PAGE.values())
            ),
        ),
        _table(
            ("Direct write", "Model", "Example"),
            (
                (label, model, _hex(packet))
                for label, model, packet in (
                    ("Light color (orange)", "QSRN", codec.rgb(*p.COLORS["orange"])),
                    ("Light timer (five minutes)", "QSRN", protocol.light_seconds(300)),
                    ("Light timer (always on)", "QSRN", protocol.light_seconds(0)),
                    ("Clock epoch and timezone", "S5RN, QSRN", time_wire),
                    ("Clock local calendar", "S5RN, QSRN", date_wire),
                    ("Countdown low byte", "RFRN", countdown_low),
                    ("Countdown high byte and return position", "RFRN", countdown_high),
                    ("Read repeat alarms", "S5RN, QSRN", protocol.alarm_list()),
                    ("Delete repeat alarm 3", "S5RN, QSRN", protocol.alarm_delete(3)),
                )
            ),
        ),
        _table(
            ("Session action", "Nordic", "Framed left", "Framed right"),
            (
                (
                    label,
                    _hex(codec.function(opcode, action=function, single=True)),
                    _hex(codec.function(opcode, action=function)),
                    _hex(codec.function(opcode, 1)) if label == "STOP" else "",
                )
                for label, opcode, function in (
                    ("STOP", codec.STOP, ""),
                    ("Initialize", 0, "deviceFunctionItemExitLimit"),
                    ("Check clock", 1, "deviceFunctionItemCheckClock"),
                    ("Check light", 1, "deviceFunctionItemCheckLight"),
                    ("Check music", 1, "deviceFunctionItemCheckMusic"),
                )
            ),
        ),
        _table(
            ("Timing", "Value"),
            (
                ("Motor refresh", f"{TICK_MS} ms"),
                ("GATT operation timeout", f"{IO_TIMEOUT_S:g} s"),
                ("Menu queries", f"{PROBE_MS} ms apart"),
                ("Incomplete notification expiry", f"{EXPIRY_MS} ms"),
                (
                    "RGB timer range",
                    f"{p.LIGHT_TIMER_SECONDS[0]}–{p.LIGHT_TIMER_SECONDS[-1]} seconds",
                ),
            ),
        ),
    )
