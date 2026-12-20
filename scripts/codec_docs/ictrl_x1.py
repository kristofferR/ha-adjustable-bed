"""Generate iCtrl entry, timing, control and completion tables."""

from custom_components.adjustable_bed.codec import ictrl_x1 as codec
from custom_components.adjustable_bed.profiles.ictrl_x1 import (
    B1,
    K1,
    LAYOUTS,
    PRIMARY_KEYS,
    PROFILES,
    SELECTORS,
)

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/ictrl-x1.md"


def bed_types() -> dict[str, tuple[str, ...]]:
    return {key: (key,) for key in PROFILES}


def profiles() -> str:
    return _block(
        _table(
            ("Bed type", "Device name contains", "Startup", "Held key", "STOP"),
            [(
                f"`{app.bed_type}`", f"`{app.name_fragment}`",
                "Query, then subscribe", f"{app.interval_ms} ms between attempts",
                f"{app.stop_count} attempts, {app.interval_ms} ms after each",
            ) for app in PROFILES.values()],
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
        ("Action or held key", "Frame"),
        [
            ("Entry or position query", _hex(codec.QUERY)),
            *((
                ", ".join([key, *(alias for alias, wire in PRIMARY_KEYS.items() if wire == key)]),
                _hex(codec.movement(key)),
            ) for key in codec.DIRECTIONS),
            ("Global STOP", _hex(codec.STOP)),
            ("Recall six zero bytes (example)", _hex(codec.target(bytes(6)))),
        ],
    ))


def layouts() -> str:
    selectors = {number: _hex(raw) for raw, number in SELECTORS.items()}
    labels = {"back": "Reclining", "head": "headrest", "lumbar": "lumbar"}
    return _block(_table(
        ("Layout", "Selection", "X1 controls", "K1 controls", "X1 / K1 memories",
         "B1 memories", "K1 Home release", "Home frame"),
        [
            (
                str(n), selectors.get(n, "Fallback" if n == 0 else "Pair test"),
                ", ".join(labels[m] for m in row.motors),
                ", ".join(labels.get(m, m) for m in K1.layouts[n].motors),
                str(row.slots), str(B1.layouts[n].slots),
                "Stop" if K1.layouts[n].hold_home else "None",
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
