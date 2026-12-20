"""Neuma By Duroflex transport, timings and two-chamber commands."""

from custom_components.adjustable_bed.codec import neuma
from custom_components.adjustable_bed.profiles.neuma import NEUMA

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/neuma.md"


def profile() -> str:
    return _block(
        f"Bed type `{NEUMA.key}`. Require the command service and a name starting with "
        f"`{NEUMA.name_prefix}` (case-sensitive). Check the platform name first and "
        "use the advertised local name only when the platform name is empty.",
        _table(
            ("Event", "Timing"),
            (
                ("Before the pressure check", f"{NEUMA.connection_wait} s"),
                ("Pressure check", f"{NEUMA.pressure_cycles} queries per side, left then right"),
                ("Pressure read after write response", f"{NEUMA.pressure_delay:g} s"),
                ("After the initial pressure check", f"{NEUMA.ready_wait} s"),
                ("Status read after write response", f"{NEUMA.status_delay * 1000:g} ms"),
                ("Next query after a status read", f"{NEUMA.poll_gap:g} s"),
                ("First eligible confirmation", f"Poll {NEUMA.ignore_polls + 1}"),
                ("Time per step, queen", f"{NEUMA.queen_step} s"),
                ("Time per step, king or unknown", f"{NEUMA.default_step} s"),
                ("Individual GATT operation timeout", f"{NEUMA.operation_timeout} s"),
            ),
        ),
    )


def transport() -> str:
    return _block(
        _table(
            ("Operation", "Service", "Characteristic"),
            (
                ("Command, write with response", f"`{neuma.SERVICE}`", f"`{neuma.WRITE}`"),
                ("Query result, read", f"`{neuma.READ_SERVICE}`", f"`{neuma.READ}`"),
            ),
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Set or recall firmness", "Left", "Right"),
            ((str(n), *(_hex(neuma.firmness(s, n)) for s in neuma.SIDES)) for n in neuma.LEVELS),
        ),
        _table(
            ("Side", "Query pressure", "Query adjustment", "Completion reply"),
            (
                (
                    s.title(),
                    _hex(neuma.PRESSURE[s]),
                    _hex(neuma.STATUS[s]),
                    f"`{neuma.COMPLETE[s]:02X}`",
                )
                for s in neuma.SIDES
            ),
        ),
    )


BLOCKS: list[Block] = [
    (GUIDE, "neuma-profile", profile),
    (GUIDE, "neuma-transport", transport),
    (GUIDE, "neuma-commands", commands),
]
