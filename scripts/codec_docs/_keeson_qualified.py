"""Generated command tables for Keeson apps with qualified links."""

from datetime import datetime

from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.const import (
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.profiles import (
    gardaflex,
    hugel,
    keeson_qualified,
    sherwood,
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


def render_hugel() -> str:
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            [
                ("Write with response", f"`{codec.JALON_WRITE_SERVICE}`", f"`{codec.JALON_WRITE}`"),
                ("Notify or indicate", f"`{codec.JALON_NOTIFY_SERVICE}`", f"`{codec.JALON_NOTIFY}`"),
            ],
        ),
        _table(
            ("Control", "Frame"),
            [
                ("Connection confirmation", _hex(hugel.CONFIRMATION)),
                *((action.name.replace("_", " ").capitalize(), _hex(hugel.encode(action)))
                  for action in hugel.Action),
            ],
        ),
        _table(
            ("Timing", "Value"),
            [
                ("Connection confirmation", f"{hugel.CONFIRMATION_COUNT} at {hugel.CONFIRMATION_INTERVAL_S:g} s intervals"),
                ("First held frame and refresh interval", f"{hugel.REFRESH_MS} ms"),
                ("Release after hold ends", f"{hugel.RELEASE_MS} ms"),
                ("Home Assistant button press", f"{hugel.PRESS_MS} ms"),
                ("Maximum movement hold", f"{hugel.MAX_HOLD_MS:,} ms"),
            ],
        ),
    )


def render_sherwood() -> str:
    actions = [
        *((key.replace("_", " ").capitalize(), "Held", word)
          for key, word in sherwood.MOVES.items()),
        ("Reset (confirmed press)", "Held", sherwood.RESET),
        ("Release", "After a hold", codec.RELEASE),
        *((label, "One shot", word) for word, label in sherwood.PRESETS.values()),
        *((label, "One shot", word) for word, label in sherwood.MASSAGE.values()),
        (sherwood.LIGHT_LABEL, "One shot", sherwood.LIGHT),
    ]
    return _block(
        _table(
            ("Role", "Characteristic"),
            [("Writer", f"`{KEESON_BASE_WRITE_CHAR_UUID}`"),
             ("Timer notification", f"`{KEESON_BASE_NOTIFY_CHAR_UUID}`")],
        ),
        _table(
            ("Control", "Gesture", "Word", "Frame"),
            [(label, gesture, f"`0x{word:08X}`", _hex(codec.frame(word)))
             for label, gesture, word in actions],
        ),
        _table(
            ("Timing", "Value"),
            [("Hold refresh", f"{keeson_qualified.REFRESH_MS} ms"),
             ("Home Assistant tap", f"{keeson_qualified.TAP_MS} ms")],
        ),
        _table(
            ("Timer report (zero-based offsets)", "Value"),
            [("Length", f"{sherwood.TIMER_LENGTH} bytes"),
             ("Required clear flag", f"Byte {sherwood.TIMER_FLAGS_OFFSET}, `0x{sherwood.TIMER_BLOCKED_FLAG:02X}`"),
             ("Timer byte", str(sherwood.TIMER_VALUE_OFFSET))],
        ),
        _table(
            ("Timer byte", "Reported minutes"),
            [(f"`0x{value:02X}`", str(minutes)) for value, minutes in sherwood.TIMER_MINUTES.items()],
        ),
    )


BLOCKS = [
    ("docs/beds/keeson.md", "keeson-soflier", render_soflier),
    ("docs/beds/keeson.md", "keeson-gardaflex", render_gardaflex),
    ("docs/beds/keeson.md", "keeson-hugel", render_hugel),
    ("docs/beds/keeson.md", "keeson-smartrest", render_smartrest),
    ("docs/beds/keeson.md", "keeson-sherwood", render_sherwood),
]
