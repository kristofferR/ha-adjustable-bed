"""Generated command tables for the Soflier Keeson profile."""

from datetime import datetime

from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.const import (
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.profiles import soflier as app
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    moves = [(key.replace("_", " ").capitalize(), word) for key, word in app.MOVES.items()]
    presets = [(label, word) for word, label in app.PRESETS.values()]
    return _block(
        _table(
            ("Role", "Characteristic"),
            [("Writer", f"`{KEESON_BASE_WRITE_CHAR_UUID}`"),
             ("Receiver", f"`{KEESON_BASE_NOTIFY_CHAR_UUID}`")],
        ),
        _table(
            ("Control", "Word", "Frame"),
            [(label, f"`0x{word:08X}`", _hex(codec.frame(word)))
             for label, word in [*moves, ("Release", codec.RELEASE), *presets]],
        ),
        _table(
            ("Clock and timing", "Value"),
            [
                ("Clock at 2026-12-02 06:07:08 local time", _hex(codec.clock(datetime(2026, 12, 2, 6, 7, 8)))),
                ("Direction refresh", f"{app.REFRESH_MS} ms"),
                ("Home Assistant tap", f"{app.TAP_MS} ms"),
                ("Wait after startup clock write", f"{app.CLOCK_SETTLE_S:g} s"),
            ],
        ),
    )


BLOCKS = [("docs/beds/keeson.md", "keeson-soflier", render)]
