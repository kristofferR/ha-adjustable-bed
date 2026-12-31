"""Smart Mattress Pro routes and command examples."""

from custom_components.adjustable_bed.codec import smart_mattress_pro as codec
from custom_components.adjustable_bed.const import BED_TYPE_SMART_MATTRESS_PRO
from custom_components.adjustable_bed.profiles import smart_mattress_pro as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/smart-mattress-pro.md"


def transport() -> str:
    return _block(
        _table(
            ("Profile", "Bed type", "Service", "Write", "Notify or indicate"),
            [
                (
                    "[MED Bluetooth](#med-bluetooth)",
                    f"`{BED_TYPE_SMART_MATTRESS_PRO}`",
                    f"`{codec.SERVICE}`",
                    f"`{codec.WRITE}`",
                    f"`{codec.NOTIFY}`",
                )
            ],
        ),
        "The service carries the following cell numbers in wire order. "
        + ", ".join(map(str, codec.CELL_ORDER))
        + ".",
    )


def commands() -> str:
    return _block(
        _table(("Preset or mode", "Frame"), ((p.name, _hex(p.frame())) for p in app.PRESETS)),
        _table(
            ("Setting", "Choice", "Frame"),
            (
                (
                    s.key.replace("_", " ").capitalize(),
                    v + " min" if s.options == app.HOLD else v.capitalize(),
                    _hex(s.frame(v)),
                )
                for s in (*app.SETTINGS, app.TURN)
                for v in s.options
            ),
        ),
        _table(
            ("Cell adjustment", "Strength", "Frame for cell 1"),
            (
                (
                    direction.capitalize(),
                    strength.capitalize(),
                    _hex(codec.adjust([1], direction, level)),
                )
                for direction in ("raise", "lower")
                for level, strength in enumerate(app.STRENGTHS)
            ),
        ),
    )


BLOCKS: list[Block] = [
    (GUIDE, "smart-mattress-pro-transport", transport),
    (GUIDE, "smart-mattress-pro-commands", commands),
]
