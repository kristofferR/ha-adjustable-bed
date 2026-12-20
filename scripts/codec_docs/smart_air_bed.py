"""Generate the Smart Air Bed pressure tables in the PV20 guide."""

from custom_components.adjustable_bed.codec import smart_air_bed as codec
from custom_components.adjustable_bed.profiles import smart_air_bed as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/smart-zone-bed.md"


def layouts() -> str:
    return _block(
        _table(
            ("Name prefixes", "Left or single channels", "Right channels"),
            (
                (
                    ", ".join(f"`{key}`" for key, value in app.MODELS.items() if value == layout),
                    ", ".join(map(str, layout.channels[0])),
                    ", ".join(map(str, layout.channels[1])) if layout.dual else "Single",
                )
                for layout in dict.fromkeys(app.MODELS.values())
            ),
        )
    )


def scales() -> str:
    return _block(
        _table(
            ("Lowercase name prefixes", "Raw range", "Displayed range", "Step"),
            (
                (
                    ", ".join(f"`{key}`" for key, value in app.SCALES.items() if value == scale)
                    or "Default",
                    f"{scale.minimum}–{scale.maximum}",
                    f"{scale.low}–{scale.high}",
                    str(scale.step),
                )
                for scale in dict.fromkeys((*app.SCALES.values(), app.DEFAULT))
            ),
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Command", "Example frame", "Scope and timing"),
            (
                (
                    "Read scale",
                    _hex(codec.SCALE_QUERY),
                    f"On connection, retry once after {app.RETRY * 1000:g} ms",
                ),
                (
                    "Read status",
                    _hex(codec.STATUS_QUERY),
                    f"On connection and every {app.POLL * 1000:g} ms",
                ),
                (
                    "Increase pressure",
                    _hex(codec.pump(0)),
                    "One channel, also the auto-fill fallback",
                ),
                ("Decrease pressure", _hex(codec.pump(1, deflate=True)), "One channel"),
                ("Auto-fill", _hex(codec.pump(1, fast=True)), "One channel"),
                ("Set pressure", _hex(codec.pressure(3, 30)), "Channel 3, raw target 30"),
                ("Recall pressure", _hex(codec.recall(1, whole=False)), "One-zone side"),
                ("Recall pressure", _hex(codec.recall(0, whole=True)), "Multi-zone side"),
                (
                    "Save pressure",
                    _hex(codec.save(2)),
                    f"Per distinct channel, {app.SAVE_INTERVAL * 1000:g} ms apart",
                ),
                ("Stop", _hex(codec.STOP), "Whole pump"),
            ),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Service UUID contains", "Write", "Listen"),
            ((f"`{part}`", "Without response", "Notify") for part in app.SERVICE_PARTS),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "smart-air-layouts", layouts),
    (GUIDE, "smart-air-scales", scales),
    (GUIDE, "smart-air-commands", commands),
    (GUIDE, "smart-air-transport", transport),
]
