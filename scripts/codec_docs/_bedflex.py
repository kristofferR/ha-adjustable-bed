"""BedFlex route and commands."""

from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import bedflex as app
from scripts.codec_docs._common import _block, _hex, _table

_LABELS = {
    "head_up": "Head up",
    "head_down": "Head down",
    "feet_up": "Feet up",
    "feet_down": "Feet down",
    "flat": "Flat",
    "save_zero_g": "Save zero gravity",
}


def render() -> str:
    """The app's nine keys, each one frame for each tap."""
    keys = {
        **{_LABELS[button]: code for button, code in (app.PROFILE.codes or {}).items()},
        **{f"M{slot}": recall for slot, (recall, _) in enumerate(app.PROFILE.memory, 1)},
    }
    return _block(
        _table(
            ("Route", "Value"),
            [
                ("Service", f"`{app.SERVICE_UUID}`"),
                ("Write characteristic", f"`{app.WRITE_UUID}`"),
            ],
        ),
        _table(
            ("Control", "Frame", "Timing"),
            ((label, _hex(codec.command(code)), "once") for label, code in keys.items()),
        ),
    )


BLOCKS = [("docs/beds/richmat.md", "bedflex", render)]
