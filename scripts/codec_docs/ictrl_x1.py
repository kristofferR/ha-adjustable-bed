"""Generate iCtrl X1 entry, timing, control and completion tables."""

from custom_components.adjustable_bed.codec import ictrl_x1 as codec
from custom_components.adjustable_bed.const import BED_TYPE_ICTRL_X1
from custom_components.adjustable_bed.profiles.ictrl_x1 import LAYOUTS, SELECTORS, X1

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/ictrl-x1.md"


def bed_types() -> dict[str, tuple[str, ...]]:
    return {BED_TYPE_ICTRL_X1: (BED_TYPE_ICTRL_X1,)}


def profiles() -> str:
    return _block(
        _table(
            ("Bed type", "Device name contains", "Startup", "Held key", "STOP"),
            [(
                f"`{BED_TYPE_ICTRL_X1}`", f"`{X1.name_fragment}`",
                "Query, then subscribe", f"{X1.interval_ms} ms between attempts",
                f"{X1.stop_count} attempts, {X1.interval_ms} ms after each",
            )],
        ),
    )


def transports() -> str:
    return _block(_table(
        ("Role", "Service UUID", "Characteristic UUID"),
        [("Write", f"`{codec.SERVICE}`", f"`{codec.WRITE}`"),
         ("Notify", f"`{codec.SERVICE}`", f"`{codec.NOTIFY}`")],
    ))


def commands() -> str:
    return _block(_table(
        ("Action", "Frame"),
        [
            ("Entry or position query", _hex(codec.QUERY)),
            *((key, _hex(codec.movement(key))) for key in codec.DIRECTIONS),
            ("Global STOP", _hex(codec.STOP)),
            ("Recall six zero bytes (example)", _hex(codec.target(bytes(6)))),
        ],
    ))


def layouts() -> str:
    selectors = {number: _hex(raw) for raw, number in SELECTORS.items()}
    labels = {"back": "Reclining", "head": "headrest", "lumbar": "lumbar"}
    return _block(_table(
        ("Layout", "Selection", "Motors", "Memories", "Home frame"),
        [
            (
                str(n), selectors.get(n, "Fallback" if n == 0 else "Pair test"),
                ", ".join(labels[m] for m in row.motors), str(row.slots),
                _hex(codec.target(row.home)) if row.home else "None",
            )
            for n, row in LAYOUTS.items()
        ],
    ))


def responses() -> str:
    return _block(_table(
        ("Marker", "Where it restores controls"),
        [
            (_hex(codec.TERMINATED), "Prefix or suffix"),
            (_hex(codec.PREFIX_END), "Prefix only"),
            (_hex(codec.SUFFIX_END), "Suffix only"),
        ],
    ))


BLOCKS: list[Block] = [
    (GUIDE, f"ictrl-x1-{render.__name__}", render)
    for render in (profiles, transports, commands, layouts, responses)
]
