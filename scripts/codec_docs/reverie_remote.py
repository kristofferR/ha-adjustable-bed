"""Render the Reverie Remote app's distinct code paths."""

from custom_components.adjustable_bed.codec import reverie as codec
from custom_components.adjustable_bed.profiles import reverie_remote as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/reverie.md"


def commands() -> str:
    rows = [
        (action.replace("_", " ").capitalize(), _hex(codec.frame((code,))))
        for action, code in (app.MOVEMENT | app.HELD_PRESETS | app.DIRECTIONAL_MASSAGE).items()
    ]
    rows += [
        ("Release massage adjustment", _hex(codec.frame((app.MASSAGE_RELEASE,)))),
        ("Wave 1 after massage stop", _hex(codec.frame((app.WAVES["1"],)))),
        ("Wave 2 after massage stop", _hex(codec.frame((app.WAVES["2"],)))),
        ("Nightlight toggle", _hex(codec.frame(()))),
        ("Nightlight brightness, level 5", _hex(codec.nightlight_brightness(5))),
        ("Nightlight timeout, 5 minutes", _hex(codec.nightlight_timeout(300))),
        ("Disable light timeout", _hex(codec.nightlight_timeout(0))),
    ]
    return _block(_table(("Control", "Example frame"), rows))


def timing() -> str:
    ceiling = app.EXECUTION.hold_ceiling_ms
    assert ceiling is not None
    return _block(
        _table(
            ("Home Assistant timing", "Duration"),
            (("Tap", f"{app.TAP_MS} ms"), ("Hold ceiling", f"{ceiling / 1000:g} s")),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "reverie-remote-commands", commands),
    (GUIDE, "reverie-remote-timing", timing),
]
