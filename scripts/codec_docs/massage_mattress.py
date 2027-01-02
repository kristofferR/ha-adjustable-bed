"""Massage Mattress receive tables, from its app and notification decoder."""

from custom_components.adjustable_bed.codec import massage_mattress as wire
from custom_components.adjustable_bed.const import BED_TYPE_MASSAGE_MATTRESS
from custom_components.adjustable_bed.profiles import massage_mattress as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/massage-mattress.md"


def profile() -> str:
    return _block(
        _table(
            ("Profile", "Bed type", "Advertised name contains"),
            (("Massage Mattress", f"`{BED_TYPE_MASSAGE_MATTRESS}`", f"`{app.NAME}`"),),
        )
    )


def transport() -> str:
    return _block(
        _table(("Role", "Characteristic", "Service"), (("Reports", f"`{wire.NOTIFY}`", "Any"),))
    )


def reports() -> str:
    return _block(
        _table(
            ("Type", "Subtype", "Reading"),
            (
                (f"`{wire.STATUS:02X}`", "Any", "Program, intensity, timer and time in seconds"),
                (f"`{wire.EVENT:02X}`", "Varies", "A settings change or switch-off"),
                (f"`{wire.DETAIL:02X}`", f"`{wire.FIRMWARE:02X}`", "Firmware version"),
                (f"`{wire.DETAIL:02X}`", f"`{wire.HISTORY:02X}`", "Daily minutes per program"),
            ),
        ),
        _table(("Program", "Name"), ((str(n), name) for n, name in app.PROGRAMS.items())),
        "Intensity levels are " + ", ".join(map(str, app.INTENSITIES)) + ".",
        _table(
            ("Timer", "Minutes"),
            ((str(n), str(minutes)) for n, minutes in app.TIMER_MINUTES.items()),
        ),
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "massage-mattress-profile", profile),
    (GUIDE, "massage-mattress-transport", transport),
    (GUIDE, "massage-mattress-reports", reports),
)
