"""Generate the Sofasis guide's transport, frame and timing tables."""

from custom_components.adjustable_bed.codec import sofasis as codec
from custom_components.adjustable_bed.profiles import sofasis as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/sofasis.md"
_UNIT = "AA:BB:CC:DD:EE:02"


def bed_types() -> dict[str, tuple[str, ...]]:
    return {"sofasis": ("sofasis_home",)}


def transports() -> str:
    return _block(_table(("Role", "Characteristic UUID", "Access"), [
        ("Commands", f"`{codec.COMMAND}`", "Write with response where offered, otherwise without"),
        ("Unit list", f"`{codec.UNITS}`", "Notify or indicate"),
        ("Status", f"`{codec.STATUS}`", "Notify or indicate"),
        ("Information", f"`{codec.INFO}`", "Read"),
    ]))


def _text(frame: bytes) -> str:
    return f"`{frame.decode()}`"


def commands() -> str:
    def row(name: str, action: codec.Action, duration_ms: int | None = None) -> tuple[str, ...]:
        return (
            name, _text(codec.movement(1, action, None, duration_ms)),
            _text(codec.movement(1, action, _UNIT, duration_ms)),
        )

    return _block(_table(("Control", "Main unit", "Additional unit"), [
        row("Open, held", "FWD"),
        row("Close, held", "REV"),
        row("Open for a set time", "FWD", app.RUN_MS),
        row("Close for a set time", "REV", app.RUN_MS),
        row("STOP", "STOP"),
        ("Unit list", _text(codec.list_units(1)), "Asked of the main unit only"),
    ]))


def timing() -> str:
    def seconds(ms: float) -> str:
        return f"{ms / 1000:g} s"

    assert app.EXECUTION.hold_ceiling_ms is not None
    return _block(_table(("Press", "Start frame", "STOP is sent"), [
        ("Hold", "Without `dur`", f"On release, when the motor reports that it stopped, or after {seconds(app.EXECUTION.hold_ceiling_ms)}"),
        ("Open or Close, unit with current sensing", "Without `dur`",
         f"After {seconds(app.MAX_RUN_MS)}, unless the motor reports that it stopped"),
        ("Open or Close, other units", f"`dur` {app.RUN_MS}",
         f"After {seconds(app.RUN_MS + app.STOP_MARGIN_MS)}, unless the motor reports that it stopped"),
        ("Timed move", "`dur` with the chosen time",
         f"{seconds(app.STOP_MARGIN_MS)} after that time, at most after {seconds(app.MAX_RUN_MS)}, "
         "unless the motor reports that it stopped"),
    ]))


BLOCKS: list[Block] = [
    (GUIDE, f"sofasis-{render.__name__}", render) for render in (transports, commands, timing)
]
