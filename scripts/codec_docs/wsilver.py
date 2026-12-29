"""Generated command tables for W.Silver Products."""

from custom_components.adjustable_bed.beds.richmat_mh import protocol as mh_frames
from custom_components.adjustable_bed.beds.ruf_richmat import wsilver
from scripts.codec_docs._common import _block, _hex, _table


def render_wsilver_controls() -> str:
    rows = (
        (model.upper(), name, _hex(mh_frames.control_frame(code)))
        for model, controls in wsilver.SPECIAL_TAPS.items()
        for _, name, code in controls
    )
    return _block(
        _table(("Model", "Control", "Frame in mode 0"), rows),
        _table(
            ("Operation", "Example at 22:45:12 local time"),
            (
                (
                    "Call-page clock",
                    " / ".join(_hex(frame) for frame in mh_frames.clock_frames(22, 45, 12)),
                ),
            ),
        ),
    )


BLOCKS = [("docs/beds/ruf-richmat-apps.md", "wsilver-controls", render_wsilver_controls)]
