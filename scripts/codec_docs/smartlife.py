"""Smartlife tables from registration profiles and the shared codec."""

from datetime import UTC, datetime, time

from custom_components.adjustable_bed.codec import king_care as text
from custom_components.adjustable_bed.codec import smartlife as wire
from custom_components.adjustable_bed.const import BED_TYPE_SMARTLIFE
from custom_components.adjustable_bed.profiles import berex, king_care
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
                ("Write and receive", f"`{app.CHANNEL}`"),
                ("Mobile notification descriptor", f"`{app.CCCD}`"),
                ("iOBED service and characteristics", "Chosen from the live services"),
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


def mobile_profiles() -> str:
    return _block(
        _table(
            ("App", "Product type", "Sleeper controls"),
            (
                (app.MOBILE_APPS[p.variant], f"`{p.key}`", ", ".join(app.SIDES[s] for s in p.sides))
                for p in app.MOBILE.values()
            ),
        )
    )


def mobile_commands() -> str:
    alarm = wire.Alarm("R", 1, True, time(7, 5), tuple(range(5)))
    rows = [
        ("Set clock", wire.clock(datetime(2026, 12, 15, 7, 5, tzinfo=UTC))),
        ("Firmware version", wire.VERSION),
        ("Read firmness", wire.firmness("L")),
        ("Apply firmness", wire.firmness("L", 5)),
        ("Relaxation status", wire.relaxation("L")),
        ("Start relaxation", wire.relaxation("L", True)),
        ("Stop relaxation", wire.relaxation("L", False)),
        ("Read minutes", wire.duration("L")),
        *((f"Set {v} minutes", wire.duration("L", int(v))) for v in app.DURATIONS),
        ("Read pressure relief", wire.relief("R")),
        *(
            (f"Pressure relief {v}", wire.relief("L", app.RELIEF.index(v)))
            for v in ("off", "automatic")
        ),
        ("Read self-check", wire.self_check("L")),
        ("Schedule self-check", wire.self_check("L", alarm.at)),
        ("Calibrate pressure", wire.CALIBRATE),
        ("Calibration status", wire.CALIBRATING),
        ("List alarms", wire.ALARMS),
        ("Add, edit or toggle", alarm.write()),
        ("Delete either side", wire.mobile_delete(alarm.index)),
        ("Today's sleep (iOBED only)", wire.today("R")),
        *((f"{unit} coverage", wire.coverage_for("R", unit)) for unit in "DMY"),
        *((f"{key} summary", wire.summary_for("R", key)) for key in (20261215, 202612, 2026)),
    ]
    return _block(
        _table(
            ("Action", "Example ASCII write", "Awaited signal"),
            (
                (name, f"`{req.data.decode()}`", f"`{wire.mobile_signal(req)}`")
                for name, req in rows
            ),
        )
    )


def mobile_timing() -> str:
    return _block(
        _table(
            ("Operation", "Seconds"),
            (
                (name, f"{value:g}")
                for name, value in (
                    ("Bluetooth write timeout", app.MOBILE_IO),
                    ("Reply per attempt", app.MOBILE_REPLY),
                    ("Before coverage, then before alarms", app.MOBILE_START),
                    ("Status steps, settings slots and control readback", app.MOBILE_STEP),
                    ("Status polling", app.MOBILE_POLL),
                    ("Cold settings wait", app.MOBILE_SETTINGS),
                    ("Before a summary batch", app.MOBILE_BATCH),
                    ("Pending history row", app.MOBILE_PENDING),
                )
            ),
        )
    )


def iobed_timing() -> str:
    return _block(
        _table(
            ("Operation", "Seconds"),
            (
                (name, f"{value:g}")
                for name, value in (
                    ("Status steps on connection and side change", app.IOBED_STEP),
                    ("Before today's sleep, alarms and the minutes readback", app.IOBED_STEP),
                    ("Status steps while polling", app.IOBED_POLL),
                    ("Between left and right pressure relief", app.IOBED_RELIEF),
                    ("Before today's sleep is read again", app.IOBED_SLEEP),
                )
            ),
        )
    )


def iobed_services() -> str:
    """16-bit services the app leaves out before it looks for the mattress."""
    return _block(
        _table(
            ("First", "Last"),
            ((f"`{r.start:#06x}`", f"`{r.stop - 1:#06x}`") for r in app.IOBED_SKIPPED),
        )
    )


def berex_profiles() -> str:
    return _block(
        _table(
            ("Model", "Product type", "Sides", "Zones, relax and alarms", "Lift, care and flat"),
            (
                (
                    model.label,
                    f"`{key}`",
                    ", ".join(app.SIDES[side] for side in model.sides),
                    "Yes" if model.comfort else "No",
                    "Yes" if model.posture else "No",
                )
                for key, model in berex.MODELS.items()
            ),
        )
    )


def berex_commands() -> str:
    now = datetime(2026, 12, 23, 7, 5, 9, tzinfo=UTC)
    alarm = wire.Alarm("L", 1, True, time(6, 30), tuple(range(5)))
    deluxe, plus, double = "Deluxe, DeluxePlus", "DeluxePlus", "Deluxe and DeluxePlus, two sleepers"
    rows = [
        ("Set clock", text.clock(now), "All"),
        ("Read side mode", text.MODE, "Two sleepers"),
        ("Both sides together", text.mode(True), double),
        ("Separate sides", text.mode(False), double),
        ("Read firmness", text.firmness("L"), "All"),
        ("Set or recall firmness", text.firmness("L", 5), "All"),
        ("Save firmness", text.firmness("L", 5, save=True), "All"),
        ("Read saved firmness", text.saved_firmness("L"), "All"),
        ("Read every zone", text.ZONES, deluxe),
        ("Read every saved zone", text.MEMORIES, deluxe),
    ]
    for zone, name in app.ZONES.items():
        rows += [
            (f"Set or recall {name} firmness", text.firmness("L", 5, zone=zone), deluxe),
            (f"Save {name} firmness", text.firmness("L", 5, zone=zone, save=True), deluxe),
        ]
    rows += [
        ("Relax start", text.relaxation("L", True), deluxe),
        ("Relax stop", text.relaxation("L", False), deluxe),
        ("Read relax", text.relaxation("L"), "All"),
        ("Fast relax on", text.speed("L", True), double),
        ("Fast relax off", text.speed("L", False), double),
        ("Read fast relax for both sides", text.relax_speed("L"), double),
        *(
            (f"Relax for {m} minutes", text.relax_time("L", int(m)), deluxe)
            for m in king_care.RELAX_MINUTES
        ),
        ("Read relax time", text.relax_time("L"), deluxe),
        *(
            (f"Pressure relief {name}", text.relief("L", i), f"{deluxe}, two sleepers")
            for i, name in enumerate(king_care.RELIEF)
        ),
        *(
            (f"Pressure relief {name}", text.relief("C", i), f"{deluxe}, one sleeper")
            for i, name in enumerate(king_care.RELIEF)
        ),
        ("Read pressure relief", text.relief("L"), deluxe),
        ("Self-diagnosis on", text.self_check("L", True), "All"),
        ("Self-diagnosis off", text.self_check("L", False), "All"),
        ("Read self-diagnosis", text.self_check("L"), "All"),
        ("Read body pressure", text.pressure("L"), deluxe),
        ("Reset air cells", text.RESET_CELLS, "All"),
        ("Read reset progress", text.RESET_PROGRESS, "All"),
        ("Firmware version", text.VERSION, "All"),
        ("List alarms", text.ALARMS, deluxe),
        ("Save alarm", alarm.write(), deluxe),
        ("Delete alarm", alarm.write(delete=True), deluxe),
        ("Read stored history dates", text.DATES, deluxe),
        (
            "Read hourly turns",
            text.turns("L", now.date().replace(day=1), now.date()),
            deluxe,
        ),
    ]
    for part in king_care.PARTS:
        rows += [
            (f"Raise {part}", text.posture("L", part, "up"), plus),
            (f"Lower {part}", text.posture("L", part, "down"), plus),
            (f"Stop {part}", text.posture("L", part, "pause"), plus),
            (f"Read {part} posture", text.posture("L", part), plus),
            *(
                (f"{part.capitalize()} care, {n} rounds", text.care("L", part, int(n)), plus)
                for n in king_care.CARE_ROUNDS
            ),
            (f"Stop {part} care", text.stop_care("L", part), plus),
            (f"Read {part} care", text.care("L", part), plus),
        ]
    rows += [
        ("Flatten", text.flat("L", True), plus),
        ("Stop flattening", text.flat("L", False), plus),
        ("Read flattening", text.flat("L"), plus),
    ]
    return _block(
        _table(
            ("Action", "Example ASCII write", "Models"),
            ((name, f"`{request.data.decode()}`", models) for name, request, models in rows),
        )
    )


def berex_timing() -> str:
    return _block(
        _table(
            ("Step", "Seconds"),
            (
                (name, f"{value:g}")
                for name, value in (
                    ("Between two writes", king_care.WRITE_GAP),
                    ("Status refresh while connected", berex.POLL_SECONDS),
                    ("Status of a moving part", king_care.FOLLOW_SECONDS),
                    ("Between questions about something that is ending", berex.SETTLE_SECONDS),
                    ("Wait for one reply", king_care.REPLY_SECONDS),
                    ("Wait for the alarm list", king_care.LIST_SECONDS),
                    ("Wait for one sleeper's history", king_care.HISTORY_SECONDS),
                )
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "smartlife-berex-profiles", berex_profiles),
    (GUIDE, "smartlife-berex-commands", berex_commands),
    (GUIDE, "smartlife-berex-timing", berex_timing),
    (GUIDE, "smartlife-iobed-timing", iobed_timing),
    (GUIDE, "smartlife-iobed-services", iobed_services),
    (GUIDE, "smartlife-mobile-profiles", mobile_profiles),
    (GUIDE, "smartlife-mobile-commands", mobile_commands),
    (GUIDE, "smartlife-mobile-timing", mobile_timing),
    (GUIDE, "smartlife-transport", transport),
    (GUIDE, "smartlife-commands", commands),
    (GUIDE, "smartlife-timing", timing),
]
