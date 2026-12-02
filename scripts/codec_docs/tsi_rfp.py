"""Generate TSI RFP's transport and command tables."""

from __future__ import annotations

from custom_components.adjustable_bed.codec import tsi_rfp as codec
from custom_components.adjustable_bed.profiles import tsi_rfp as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/tsi-rfp.md"


def profile() -> str:
    return _block(
        _table(
            ("Profile", "Bed type", "Selection", "Wire selector"),
            (("TSI RFP", "`tsi_rfp`", "Explicit", f"Logical AB (`{app.AB:02X}`)"),),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                (name, f"`{uuid}`")
                for name, uuid in (
                    ("Service", app.SERVICE),
                    ("Write", app.WRITE),
                    ("Notify", app.NOTIFY),
                    ("Notification CCCD", app.CCCD),
                )
            ),
        )
    )


def commands() -> str:
    offsets = ", ".join(str(i * app.BURST_INTERVAL_MS) for i in range(app.BURST_COUNT))
    return _block(
        _table(
            ("Command", "Example AB frame at CSN `01`", "Schedule"),
            (
                (
                    "Refresh receiver status",
                    _hex(codec.frame(1, app.AB, codec.STATUS)),
                    f"One write, with a {app.STATUS_REPLY_SECONDS:g} s reply window",
                ),
                (
                    "Toggle under-bed light",
                    _hex(codec.frame(1, app.AB, codec.LIGHT_TOGGLE)),
                    f"Fresh refresh within {app.STATUS_FRESH_SECONDS:g} s of its submission. "
                    f"Toggle writes at {offsets} ms, then status queries at {offsets} ms",
                ),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "tsi-rfp-profile", profile),
    (GUIDE, "tsi-rfp-transport", transport),
    (GUIDE, "tsi-rfp-commands", commands),
]
