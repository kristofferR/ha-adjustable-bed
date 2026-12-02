"""Generated command tables for Keeson apps with qualified links."""

from datetime import datetime

from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.const import (
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.profiles import (
    gardaflex,
    keeson_qualified,
    smartrest,
    soflier,
)
from scripts.codec_docs._common import _block, _hex, _table


def _render(
    moves: dict[str, int], actions: list[tuple[str, int]], local_time: datetime,
) -> str:
    directions = [(key.replace("_", " ").capitalize(), word) for key, word in moves.items()]
    return _block(
        _table(
            ("Role", "Characteristic"),
            [("Writer", f"`{KEESON_BASE_WRITE_CHAR_UUID}`"),
             ("Receiver", f"`{KEESON_BASE_NOTIFY_CHAR_UUID}`")],
        ),
        _table(
            ("Control", "Word", "Frame"),
            [(label, f"`0x{word:08X}`", _hex(codec.frame(word)))
             for label, word in [*directions, ("Release", codec.RELEASE), *actions]],
        ),
        _table(
            ("Clock and timing", "Value"),
            [
                (f"Clock at {local_time.isoformat(sep=' ')} local time", _hex(codec.clock(local_time))),
                ("Direction refresh", f"{keeson_qualified.REFRESH_MS} ms"),
                ("Home Assistant tap", f"{keeson_qualified.TAP_MS} ms"),
                ("Wait after startup clock write", f"{keeson_qualified.CLOCK_SETTLE_S:g} s"),
            ],
        ),
    )


def render_soflier() -> str:
    return _render(
        soflier.MOVES,
        [(label, word) for word, label in soflier.PRESETS.values()],
        datetime(2026, 12, 2, 6, 7, 8),
    )


def render_gardaflex() -> str:
    return _render(
        gardaflex.MOVES,
        [(label, word) for word, label in gardaflex.PRESETS.values()]
        + [("All massage on", gardaflex.ALL_MASSAGE_ON)],
        datetime(2026, 12, 2, 13, 14, 15),
    )


def render_smartrest() -> str:
    actions = [
        *((key.replace("_", " ").capitalize(), word) for key, word in smartrest.MOVES.items()),
        ("Release / STOP", codec.RELEASE),
        *((label, word) for word, label in smartrest.PRESETS.values()),
        *((f"Memory {slot}", word) for slot, word in smartrest.MEMORY.items()),
        *((f"Save Memory {slot}", word) for slot, word in smartrest.SAVE_MEMORY.items()),
        ("Save Zero gravity", smartrest.SAVE_ZERO_G),
    ]
    return _block(
        _table(
            ("Role", "Characteristic"),
            [("Writer", f"`{KEESON_BASE_WRITE_CHAR_UUID}`")],
        ),
        _table(
            ("Control", "Word", "Frame"),
            [(label, f"`0x{word:08X}`", _hex(codec.frame(word, order="big")))
             for label, word in actions],
        ),
        _table(
            ("Timing", "Value"),
            [("Home Assistant movement start deadline", f"{keeson_qualified.TAP_MS} ms")],
        ),
    )


BLOCKS = [
    ("docs/beds/keeson.md", "keeson-soflier", render_soflier),
    ("docs/beds/keeson.md", "keeson-gardaflex", render_gardaflex),
    ("docs/beds/keeson.md", "keeson-smartrest", render_smartrest),
]
