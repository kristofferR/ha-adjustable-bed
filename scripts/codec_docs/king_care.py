"""King Care tables from its models, routes and codec."""

from datetime import UTC, datetime, time

from custom_components.adjustable_bed.codec import king_care as wire
from custom_components.adjustable_bed.codec.smartlife import Alarm
from custom_components.adjustable_bed.const import BED_TYPE_KING_CARE
from custom_components.adjustable_bed.profiles import king_care as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/king-care.md"


def _text(request: wire.Request) -> str:
    return f"`{request.data.decode()}`"


def profiles() -> str:
    return _block(
        _table(
            ("Model", "Product type", "Bluetooth name starts with", "Lift, care and flat"),
            (
                (
                    model.label,
                    f"`{key}`",
                    ", ".join(f"`{name}`" for name in model.names),
                    "Yes" if model.posture else "No",
                )
                for key, model in app.MODELS.items()
            ),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "Plain text", "Wrapped text"),
            (
                ("Write", f"`{app.PLAIN.write}`", f"`{app.WRAPPED.write}`"),
                ("Notify", f"`{app.PLAIN.notify}`", f"`{app.WRAPPED.notify}`"),
                ("Used by names", "`I` or `W` as the seventh character from the end", "Others"),
                (
                    f"`{wire.MODE.data.decode()}` on the wire",
                    f"`{wire.MODE.data.hex(' ')}`",
                    f"`{wire.wrap(wire.MODE.data).hex(' ')}`",
                ),
            ),
        ),
        "",
        f"Bed type: `{BED_TYPE_KING_CARE}`. Side letters: "
        + ", ".join(f"`{letter}` {name}" for letter, name in app.SIDES.items())
        + ". Zone letters: "
        + ", ".join(f"`{letter}` {name}" for letter, name in app.ZONES.items())
        + ".",
    )


def commands() -> str:
    now = datetime(2026, 12, 21, 21, 5, 9, tzinfo=UTC)
    alarm = Alarm("L", 1, True, time(7), tuple(range(5)))
    rows = [
        ("Set clock", wire.clock(now), "All"),
        ("Read busy state", wire.BUSY, "All"),
        ("Read side mode", wire.MODE, "Two sleepers"),
        ("Both sides together", wire.mode(True), "Two sleepers"),
        ("Separate sides", wire.mode(False), "Two sleepers"),
        ("Read firmness", wire.firmness("L"), "All"),
        ("Set or recall firmness", wire.firmness("L", 5), "All"),
        ("Save firmness", wire.firmness("L", 5, save=True), "All"),
        ("Read saved firmness", wire.saved_firmness("L"), "All"),
        ("Read every zone", wire.ZONES, "All"),
    ]
    for zone, name in app.ZONES.items():
        rows += [
            (f"Read {name} firmness", wire.zone_firmness("L", zone), "All"),
            (f"Set or recall {name} firmness", wire.firmness("L", 5, zone=zone), "All"),
            (f"Save {name} firmness", wire.firmness("L", 5, zone=zone, save=True), "All"),
            (f"Read saved {name} firmness", wire.saved_firmness("L", zone), "All"),
        ]
    rows += [
        ("Relax start", wire.relaxation("L", True), "All"),
        ("Relax stop", wire.relaxation("L", False), "All"),
        ("Read relax", wire.relaxation("L"), "All"),
        *((f"Relax for {m} minutes", wire.relax_time("L", int(m)), "All") for m in app.RELAX_MINUTES),
        ("Read relax time", wire.relax_time("L"), "All"),
        ("Fast relax on", wire.speed("L", True), "Two sleepers"),
        ("Fast relax off", wire.speed("L", False), "Two sleepers"),
        ("Read fast relax", wire.relax_speed("L"), "Two sleepers"),
        *(
            (f"Pressure relief {name}", wire.relief("L", i), "All")
            for i, name in enumerate(app.RELIEF)
        ),
        ("Read pressure relief", wire.relief("L"), "All"),
        ("Self-diagnosis on", wire.self_check("L", True), "All"),
        ("Self-diagnosis off", wire.self_check("L", False), "All"),
        ("Read self-diagnosis", wire.self_check("L"), "All"),
        ("Read body pressure", wire.pressure("L"), "All"),
        ("Reset air cells", wire.RESET_CELLS, "All"),
        ("Read reset progress", wire.RESET_PROGRESS, "All"),
        ("List alarms", wire.ALARMS, "All"),
        ("Save alarm", wire.write_alarm(alarm), "All"),
        ("Delete alarm", wire.delete_alarm(alarm), "All"),
        ("Dismiss alarm", wire.DISMISS_ALARM, "All"),
        ("Read alarm activity", wire.alarm_activity("L"), "All"),
        ("Read stored history dates", wire.DATES, "All"),
        ("Read hourly turns", wire.turns("L", now.date().replace(day=1), now.date()), "All"),
        ("Delete stored sleep data", wire.DELETE_SLEEP_DATA, "All"),
    ]
    for part in app.PARTS:
        rows += [
            (f"Raise {part}", wire.posture("L", part, "up"), "S7"),
            (f"Lower {part}", wire.posture("L", part, "down"), "S7"),
            (f"Pause {part}", wire.posture("L", part, "pause"), "S7"),
            (f"Read {part} posture", wire.posture("L", part), "S7"),
            *(
                (f"{part.capitalize()} care, {n} rounds", wire.care("L", part, int(n)), "S7")
                for n in app.CARE_ROUNDS
            ),
            (f"Stop {part} care", wire.care("L", part, 3, run=False), "S7"),
            (f"Read {part} care", wire.care("L", part), "S7"),
        ]
    rows += [
        ("Flatten", wire.flat("L", True), "S7"),
        ("Stop flattening", wire.flat("L", False), "S7"),
        ("Read flattening", wire.flat("L"), "S7"),
        ("Read flat time remaining", wire.flat_remaining("L"), "S7"),
    ]
    return _block(
        _table(
            ("Action", "Example ASCII text", "Models"),
            ((name, _text(request), models) for name, request, models in rows),
        )
    )


def timing() -> str:
    return _block(
        _table(
            ("Step", "Seconds"),
            (
                (name, f"{value:g}")
                for name, value in (
                    ("Connection attempt", app.CONNECT_TIMEOUT),
                    ("Notifications on until the first write", app.START_DELAY),
                    ("Between two writes, and from a command to its status query", app.WRITE_GAP),
                    ("Status refresh while connected", app.POLL_SECONDS),
                    ("Status of a moving part", app.FOLLOW_SECONDS),
                    ("Sleep data deletion until the clock", app.CLOCK_DELAY),
                    ("Wait for one reply", app.REPLY_SECONDS),
                    ("Wait for the alarm list", app.LIST_SECONDS),
                    ("Wait for one sleeper's history", app.HISTORY_SECONDS),
                )
            ),
        )
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "king-care-profiles", profiles),
    (GUIDE, "king-care-transport", transport),
    (GUIDE, "king-care-commands", commands),
    (GUIDE, "king-care-timing", timing),
)
