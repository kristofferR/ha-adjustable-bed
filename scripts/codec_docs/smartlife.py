"""KingKoil Smartlife tables, from the two registration profiles and shared codec."""

from datetime import UTC, datetime, time

from custom_components.adjustable_bed.codec import smartlife as wire
from custom_components.adjustable_bed.const import BED_TYPE_SMARTLIFE
from custom_components.adjustable_bed.profiles import smartlife as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/smartlife.md"


def transport() -> str:
    return _block(
        _table(
            ("Role", "Value"),
            (
                ("Bed type", f"`{BED_TYPE_SMARTLIFE}`"),
                ("Service", f"`{app.SERVICE}`"),
                ("Write without response and notify or indicate", f"`{app.CHANNEL}`"),
                (
                    "Registration prefix for the extended controls",
                    f"`{app.COW_PREFIX}` (case-sensitive)",
                ),
                ("Side letters", ", ".join(f"`{s}` {label}" for s, label in app.SIDES.items())),
                ("Zone letters", ", ".join(f"`{z}` {label}" for z, label in app.ZONES.items())),
            ),
        )
    )


def commands() -> str:
    now = datetime(2026, 12, 15, 7, 5, tzinfo=UTC)
    day = now.date()
    alarm = wire.Alarm("L", 1, True, time(7, 5), tuple(range(5)))
    rows = [
        ("Set clock", wire.clock(now)),
        ("Firmware versions", wire.VERSION),
        ("Read side mode", wire.MODE),
        ("Combine", wire.mode(True)),
        ("Separate", wire.mode(False)),
        ("Read firmness", wire.firmness("L")),
        ("Set or recall firmness", wire.firmness("L", 5)),
        ("Save firmness", wire.firmness("L", 5, save=True)),
        ("Read zones", wire.ZONES),
        ("Read favorites", wire.MEMORIES),
        ("Read pressure", wire.pressure("L")),
        ("Calibrate", wire.CALIBRATE),
        ("Calibration status", wire.CALIBRATING),
        ("Relaxation status", wire.relaxation("L")),
        ("Start relaxation", wire.relaxation("L", True)),
        ("Stop relaxation", wire.relaxation("L", False)),
        ("Read speed", wire.SPEED),
        ("Fast", wire.speed("L", True)),
        ("Normal", wire.speed("L", False)),
        ("Read duration", wire.duration("L")),
        *((f"Set {v} minutes", wire.duration("L", int(v))) for v in app.DURATIONS),
        ("Read pressure relief", wire.relief("L")),
        *((f"Pressure relief {v}", wire.relief("L", i)) for i, v in enumerate(app.RELIEF)),
        ("Read self-check", wire.self_check("L")),
        ("Schedule self-check", wire.self_check("L", alarm.at)),
        ("Enable self-check", wire.self_check("L", True)),
        ("Disable self-check", wire.self_check("L", False)),
        ("List alarms", wire.ALARMS),
        ("Add, edit or toggle", alarm.write()),
        ("Remove", alarm.write(delete=True)),
        ("Day coverage", wire.coverage(False)),
        ("Month coverage", wire.coverage(True)),
        ("Day summary", wire.summary("L", day, False)),
        ("Month summary", wire.summary("L", day, True)),
        ("Turn history bounds", wire.DATES),
        ("Turns by hour", wire.turns("L", day.replace(day=1), day)),
        *(
            (
                f"{'Save' if save else 'Set or recall'} {name}",
                wire.firmness("L", 5, zone=z, save=save),
            )
            for z, name in app.ZONES.items()
            for save in (False, True)
        ),
    ]
    return _block(
        _table(
            ("Action", "Example ASCII write", "Awaited prefix"),
            (
                (
                    name,
                    f"`{request.data.decode()}`",
                    f"`{request.prefix}`" if request.prefix else "None",
                )
                for name, request in rows
            ),
        )
    )


def timing() -> str:
    return _block(
        _table(
            ("Operation", "Seconds"),
            (
                (name, f"{seconds:g}")
                for name, seconds in (
                    ("Reply timeout after write", app.REPLY_SECONDS),
                    ("Connected polling interval", app.POLL_SECONDS),
                    ("Settings readback and paced queries", app.SETTLE_SECONDS),
                    ("Standard refresh pause", app.REFRESH_DELAY),
                    ("Relaxation readback", app.RELAX_DELAY),
                    ("Alarm field delay", app.ALARM_DELAY),
                    ("Alarm list timeout", app.ALARM_TIMEOUT),
                    ("Before turn history download", app.HISTORY_DELAY),
                )
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "smartlife-transport", transport),
    (GUIDE, "smartlife-commands", commands),
    (GUIDE, "smartlife-timing", timing),
]
