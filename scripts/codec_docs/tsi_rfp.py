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
            (("TSI RFP", "`tsi_rfp`", "Bluetooth name or explicit layout", ", ".join(
                f"{label} (`{side:02X}`)" for label, side in app.CHANNELS.values()
            )),),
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
    burst = "Three writes, then three status queries"
    finite = {
        "Flat": codec.FLAT, "Zero gravity": codec.ZERO_G,
        "Increase head massage": codec.HEAD_MASSAGE,
        "Decrease head massage": codec.WEAKEN_HEAD_MASSAGE,
        "Increase foot massage": codec.FOOT_MASSAGE,
        "Start yoga": codec.ROUTINES["yoga"], "Start sleep aid": codec.ROUTINES["sleep_aid"],
        "Interrupt routine": codec.INTERRUPT,
    }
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
                *((label.replace("_", " ").capitalize(), _hex(codec.frame(1, app.AB, key)),
                   f"Held, every {app.BURST_INTERVAL_MS} ms") for label, key in codec.MOTION.items()),
                *((label, _hex(codec.frame(1, app.AB, key)), burst) for label, key in finite.items()),
                *((f"Memory {slot}: {'White or green dot position' if slot == 2 else app.POSITION_NAMES[slot]}", _hex(codec.frame(1, app.AB, key)),
                   "One write from the picker" if slot in (6, 7, 8) else
                   "Picker: one write. Direct button: three writes, then three status queries" if slot == 2 else
                   burst) for slot, key in codec.MEMORY.items()),
                ("Cycle massage mode", _hex(codec.frame(1, app.AB, codec.MASSAGE_MODE)),
                 f"Held, every {app.BURST_INTERVAL_MS} ms, then three status queries"),
                ("Set massage frequency", _hex(codec.frame(1, app.AB, codec.MASSAGE_MODE, app.FREQUENCY_DEFAULT)), burst),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "tsi-rfp-profile", profile),
    (GUIDE, "tsi-rfp-transport", transport),
    (GUIDE, "tsi-rfp-commands", commands),
]
