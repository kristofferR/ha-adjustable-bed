"""Generated transport, profiles and command tables for BANVILLE SMART CONTROL."""

from datetime import datetime, timedelta, timezone

from custom_components.adjustable_bed.codec import banville as wire
from custom_components.adjustable_bed.const import (
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.profiles import banville as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/banville.md"
AXES = {
    "head": "Head", "feet": "Foot", "tilt": "Tilt", "lumbar": "Lumbar",
    "left_head": "Left head", "right_head": "Right head", "both_heads": "Both heads",
    "left_tilt": "Left tilt", "right_tilt": "Right tilt", "both_tilts": "Both tilts",
}
PRESET_LABELS = ("Flat", "Zero gravity", "TV", "Anti-snore", "Memory 1", "Memory 2")
MOTOR_LABELS = (
    "STOP", "Head / left head up", "Head / left head down",
    "Foot / right head up", "Foot / right head down", "Both heads up", "Both heads down",
    "Tilt / right tilt up", "Tilt / right tilt down", "Lumbar / left tilt up",
    "Lumbar / left tilt down", "Foot (5 motors) up", "Foot (5 motors) down",
    "Both tilts up", "Both tilts down",
)


def profiles() -> str:
    return _block(_table(
        ("Choice", "Driver", "Controls", "Light", "Massage controls", "Massage alarm"),
        (
            (app.CHOICES[key], profile.driver.upper(),
             ", ".join(AXES[axis] for axis, _ in profile.axes),
             "Yes" if profile.has_light else "—",
             "Yes" if profile.has_massage else "—",
             "Yes" if profile.supports_massage_alarm else "—")
            for key, profile in app.PROFILES.items()
        ),
    ))


def transports() -> str:
    return _block(_table(
        ("GATT role", "UUID", "Mode"),
        (
            ("Service", f"`{NORDIC_UART_SERVICE_UUID}`", "Both drivers"),
            ("Command", f"`{NORDIC_UART_WRITE_CHAR_UUID}`", "Write without response"),
            ("Update", f"`{NORDIC_UART_READ_CHAR_UUID}`", "Notify or indicate"),
        ),
    ))


def commands() -> str:
    now = datetime(2026, 12, 2, 19, 37, 49, tzinfo=timezone(timedelta(hours=5, minutes=45)))
    light = wire.LightReport(2, True, (4, 3, 2, 1))
    return _block(
        "#### Movement",
        _table(("Action", "P1", "P2"), (
            (label, _hex(wire.movement("p1", index)), _hex(wire.movement("p2", index)))
            for index, label in enumerate(MOTOR_LABELS)
        )),
        "#### Position presets and memory",
        _table(("Preset", "P1 recall", "P2 recall", "P2 save"), (
            (label, _hex(wire.preset("p1", key)), _hex(wire.preset("p2", key)),
             "—" if key == "flat" else _hex(wire.preset("p2", key, save=True)))
            for key, label in zip(wire.PRESETS, PRESET_LABELS, strict=True)
        )),
        "#### Comfort and alarms",
        _table(("Action", "P1", "P2"), (
            ("Toggle light (example)", _hex(wire.light("p1")), _hex(wire.light("p2", light))),
            ("Query light", "—", _hex(wire.CHECK_LIGHT)),
            *(
                (f"Massage {action} (example with index 1)",
                 _hex(wire.massage("p1", action)), _hex(wire.massage("p2", action, 1)))
                for action in ("timer", "pattern", "foot", "head")
            ),
            ("Close massage timer after index 3", "—", _hex(wire.massage("p2", "timer", 3))),
            ("Query massage", _hex(wire.check_massage("p1")), _hex(wire.check_massage("p2"))),
            ("Query bed status", _hex(wire.check_state("p1")), _hex(wire.check_state("p2"))),
            ("Query wake alarm", _hex(wire.check_alarm("p1")), _hex(wire.check_alarm("p2"))),
            ("Set wake alarm (memory 1 at 06:42)",
             _hex(wire.alarm("p1", enabled=True, hour=6, minute=42)),
             _hex(wire.alarm("p2", enabled=True, hour=6, minute=42))),
            ("Clear wake alarm", _hex(wire.alarm("p1", enabled=False)), _hex(wire.alarm("p2", enabled=False))),
            ("Set local clock (example at UTC+05:45)", _hex(wire.clock("p1", now)), _hex(wire.clock("p2", now))),
            ("Initial feature query", "—", _hex(wire.check_mfp())),
        )),
    )


def timing() -> str:
    return _block(_table(
        ("Operation", "Timing"),
        (
            ("Motor refresh on both drivers and P1 preset recall", f"Immediately, then every {app.REFRESH_MS} ms"),
            ("Release or cancel", f"STOP immediately, then again after {app.RELEASE_MS} ms"),
            ("P1 preset press without a held gesture", f"Bounded to {app.PRESET_HOLD_MS / 1000:g} s"),
            ("Startup clock after subscribing or issuing P2's first query", f"{app.QUERY_DELAY_MS} ms"),
            ("Alarm refresh after set or clear", f"{app.QUERY_DELAY_MS} ms"),
            ("Massage refresh after a cycle button", f"{app.MASSAGE_QUERY_DELAY_MS} ms"),
        ),
    ))


BLOCKS: list[Block] = [
    (GUIDE, "banville-profiles", profiles),
    (GUIDE, "banville-transports", transports),
    (GUIDE, "banville-commands", commands),
    (GUIDE, "banville-timing", timing),
]
