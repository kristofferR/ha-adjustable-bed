"""Movita command and layout tables from the shipped profile."""

from custom_components.adjustable_bed.profiles import movita as app
from custom_components.adjustable_bed.profiles.keeson import encode
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    return _block(
        _table(
            ("Control", "Raise", "Lower"),
            (
                (axis, _hex(encode(app.PROFILE, up)), _hex(encode(app.PROFILE, down)))
                for axis, (up, down) in app.MOTORS.items()
            ),
        ),
        _table(("Release", "Frame"), [("STOP", _hex(encode(app.PROFILE, 0)))]),
    )


BLOCKS = [("docs/beds/keeson.md", "keeson-movita", render)]
