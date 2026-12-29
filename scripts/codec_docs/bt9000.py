"""Generated transport and command tables for BedTech BT9000."""

from custom_components.adjustable_bed.codec import cheerssleep as wire
from custom_components.adjustable_bed.profiles import bedtech as app

from ._common import _block, _hex, _table

GUIDE = "docs/beds/bt9000.md"


def render_transport() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{wire.SERVICE}`"),
                ("Write characteristic", f"`{wire.WRITE}`"),
                ("Notify characteristic", f"`{wire.NOTIFY}`"),
            ),
        )
    )


def render_commands() -> str:
    key = _table(
        ("Motion", "Frame"),
        ((name, _hex(app.command(token))) for name, token in app.MOTION.items()),
    )
    controls = _table(
        ("Control", "Frame"),
        (
            *((name, _hex(app.command(token))) for name, token in app.KEYS.items()),
            *((name, _hex(app.command(token))) for name, token in app.MEDIA_KEYS.items()),
            ("Switch Bluetooth audio (hold)", _hex(app.command(app.SWITCH_AUDIO))),
            ("Request light and audio status", _hex(wire.query(music=True))),
            ("RGB (red example)", _hex(app.rgb(255, 0, 0))),
            ("Brightness (50%)", _hex(app.brightness(50))),
            ("Music volume (50%)", _hex(app.audio_level("music", 50))),
            ("Bass (50%)", _hex(app.audio_level("bass", 50))),
            ("Sonic massage (50%)", _hex(app.audio_level("massage", 50))),
        ),
    )
    return _block(key, controls)


BLOCKS = [
    (GUIDE, "bt9000-transport", render_transport),
    (GUIDE, "bt9000-commands", render_commands),
]
