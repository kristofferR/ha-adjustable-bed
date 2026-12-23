"""Ortho-Well and OrthoWell Smart pump lines, reports and timing."""

from custom_components.adjustable_bed.beds import orthowell as beds
from custom_components.adjustable_bed.codec import orthowell as wire
from custom_components.adjustable_bed.const import BED_TYPE_ORTHO_WELL, BED_TYPE_ORTHOWELL_SMART
from custom_components.adjustable_bed.profiles import orthowell as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/orthowell.md"
_ZONES = app.APPS[BED_TYPE_ORTHO_WELL]
_SIDES = app.APPS[BED_TYPE_ORTHOWELL_SMART]


def _line(frame: bytes) -> str:
    text = frame.decode("ascii").replace("\n", "\\n")
    return f"`{text}` ({_hex(frame)})"


def _seconds(value: float) -> str:
    return f"{value:g} s"


def profiles() -> str:
    return _block(
        _table(
            ("App", "Bed type", "Bluetooth name", "L or channel 0", "R or channel 1", "Modes at first"),
            (
                (
                    item.label,
                    f"`{bed_type}`",
                    " or ".join(f"`{prefix}…`" for prefix in item.prefixes),
                    item.zones["left"].capitalize(),
                    item.zones["right"].capitalize(),
                    ", ".join(
                        f"{mode.label} {mode.pressures[0]}/{mode.pressures[1]}"
                        for mode in item.modes.values()
                    ),
                )
                for bed_type, item in app.APPS.items()
            ),
        ),
        f"Every pressure is a whole number from 0 to {wire.MAXIMUM}. Neither app names its unit.",
    )


def transports() -> str:
    return _block(
        _table(
            ("Pump", "Service", "Write", "Reports"),
            (
                ("`DG-`", f"`{wire.SERVICE}`", f"`{wire.WRITE}`", f"`{wire.WRITE}`"),
                ("`DG+`", f"`{wire.SERVICE}`", f"`{wire.WRITE}`", f"`{wire.CHANNEL_NOTIFY}`"),
            ),
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Command", "`DG-`, L", "`DG-`, R"),
            (
                *(
                    (f"Target {n}", *(_line(wire.letter_target(s, n)) for s in wire.SIDES))
                    for n in (0, 25, wire.MAXIMUM)
                ),
                ("Stop and report", *(_line(wire.letter_stop(s)) for s in wire.SIDES)),
                ("Raise until stopped", *(_line(wire.letter_run(s, up=True)) for s in wire.SIDES)),
                ("Lower until stopped", *(_line(wire.letter_run(s, up=False)) for s in wire.SIDES)),
                ("End of a sequence", _line(wire.END), "the same line"),
            ),
        ),
        _table(
            ("Command", "`DG+`, channel 0", "`DG+`, channel 1"),
            (
                *(
                    (f"Target {n}", *(_line(wire.channel_target(s, n)) for s in wire.SIDES))
                    for n in (0, 25, wire.MAXIMUM)
                ),
                ("Select for reading", *(_line(wire.channel_query(s)) for s in wire.SIDES)),
                ("Report", _line(wire.STATUS), "the same line"),
            ),
        ),
    )


def timing() -> str:
    return _block(
        _table(
            ("Step", _ZONES.label, _SIDES.label),
            (
                ("After each query", _seconds(_ZONES.query_gap), _seconds(_SIDES.query_gap)),
                (
                    "From a target to the first look at the reports",
                    _seconds(_ZONES.target_gap),
                    _seconds(_SIDES.target_gap),
                ),
                (
                    "Longest wait for one target",
                    f"{_seconds(app.PATIENCE)}, then the zone is stopped",
                    f"{_seconds(app.PATIENCE)}, then the side is held",
                ),
                (
                    "Between reports asked for while a `DG+` pump moves",
                    "–",
                    _seconds(app.STATUS_INTERVAL),
                ),
                ("Largest step while both sides move", "–", str(app.STEP)),
                ("Press without a hold", _seconds(app.PRESS_MS / 1000), "–"),
                (
                    "Longest hold",
                    _seconds(beds.LATCHED_HOLD_CEILING_MS / 1000),
                    "–",
                ),
            ),
        )
    )


BLOCKS: tuple[Block, ...] = tuple(
    (GUIDE, f"orthowell-{fn.__name__}", fn) for fn in (profiles, transports, commands, timing)
)
