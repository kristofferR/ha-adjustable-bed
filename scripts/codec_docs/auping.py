"""Generate the Auping guide's transport, frame, layout and timing tables."""

from custom_components.adjustable_bed.codec import auping as codec
from custom_components.adjustable_bed.profiles import auping as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/auping.md"
_BED_TYPES = {0: "Single", 1: "Double", 2: "Large, one mattress on two drives"}


def bed_types() -> dict[str, tuple[str, ...]]:
    return {"auping": ("auping",)}


def layouts() -> str:
    def row(reported: str, bed_type: int, count: int) -> tuple[str, ...]:
        layout = app.layout(bed_type, count, count)
        return (
            reported, ", ".join(motor.title() for motor in layout.motors),
            "Left, right or both" if layout.two_sided else "One",
        )

    return _block(_table(("Bed reports", "Motors", "Sides"), [
        *(
            row(f"{name}, {count} motor{'s' if count > 1 else ''}", bed_type, count)
            for bed_type, name in _BED_TYPES.items() for count in (1, 2, 3)
        ),
        row("Nothing (all zeros)", 0, 0),
    ]))


def transports() -> str:
    def rows(role: str, service: str, chars: dict[codec.Side, str]) -> list[tuple[str, ...]]:
        return [(f"{role}, {side}", f"`{service}`", f"`{uuid}`", "Write with response")
                for side, uuid in chars.items()]

    return _block(_table(("Role", "Service UUID", "Characteristic UUID", "Access"), [
        ("Bed information", f"`{codec.INFO_SERVICE}`", f"`{codec.INFO}`", "Read"),
        *rows("Move", codec.CONTROL_SERVICE, codec.MOVE),
        *rows("Save preset", codec.CONTROL_SERVICE, codec.STORE),
        *rows("Alarm", codec.ALARM_SERVICE, codec.ALARM),
    ]))


def motion() -> str:
    names = {**{motor: motor.title() for motor in codec.SECTIONS}, app.ALL: "All motors"}
    return _block(_table(("Control", "Up", "Down"), [
        (name, _hex(app.MOVEMENTS[f"{motor}_up"]), _hex(app.MOVEMENTS[f"{motor}_down"]))
        for motor, name in names.items()
    ]))


def presets() -> str:
    return _block(_table(
        ("Memory", "Recall, one side", "Recall, both sides", "Save, one side", "Save, both sides"),
        [(
            str(slot), *(_hex(codec.recall(slot, both_sides=both)) for both in (False, True)),
            *(_hex(codec.store(slot, both_sides=both)) for both in (False, True)),
        ) for slot in range(1, app.MEMORY_SLOTS + 1)],
    ))


def anti_snore() -> str:
    return _block(_table(("Control", "Frame"), [
        ("Anti-snore (slightly lifted position)", _hex(codec.ANTI_SNORE)),
        ("Anti-snore nudge", _hex(codec.ANTI_SNORE_NUDGE)),
        ("Anti-snore lift on", _hex(codec.ANTI_SNORE_LIFT)),
        ("Anti-snore lift off", _hex(codec.ANTI_SNORE_LOWER)),
    ]))


def alarm() -> str:
    monday = codec.alarm(codec.alarm_seconds(0, 7 * 60, 3600))
    return _block(_table(("Action", "Frame"), [
        ("Alarm on Monday at 07:00, one hour ahead of UTC (example)", _hex(monday)),
        ("No alarm on this side", _hex(codec.ALARM_OFF)),
    ]))


def release() -> str:
    assert app.EXECUTION.hold_ceiling_ms is not None
    return _block(_table(("Press", "Movement frames", "Ends after", "Release"), [
        ("Tap", "One", f"{app.TAP_MS / 1000:g} s", f"STOP, {_hex(codec.STOP)}"),
        ("Hold", "One", f"Release, or {app.EXECUTION.hold_ceiling_ms / 1000:g} s",
         f"STOP, {_hex(codec.STOP)}"),
    ]))


BLOCKS: list[Block] = [
    (GUIDE, f"auping-{render.__name__.replace('_', '-')}", render)
    for render in (layouts, transports, motion, presets, anti_snore, alarm, release)
]
