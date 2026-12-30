"""Generated command tables for W.Silver Products."""

from custom_components.adjustable_bed.beds.richmat_mh import protocol as mh_frames
from custom_components.adjustable_bed.beds.ruf_richmat import wsilver
from custom_components.adjustable_bed.beds.ruf_richmat.protocol import NORMAL_SETTINGS
from scripts.codec_docs._common import _block, _hex, _table


def render_wsilver_controls() -> str:
    rows = (
        (model.upper(), name, _hex(mh_frames.control_frame(code)))
        for model, controls in wsilver.SPECIAL_TAPS.items()
        for _, name, code in controls
    )
    mattress_names = {"pillow_duration": "Leg support duration"}
    return _block(
        _table(("Model", "Control", "Frame in mode 0"), rows),
        _table(
            ("Operation", "Example at 22:45:12 local time"),
            (
                (
                    "Call-page clock",
                    " / ".join(_hex(frame) for frame in mh_frames.clock_frames(22, 45, 12)),
                ),
                (
                    "Memory 1 countdown in 15 minutes",
                    " / ".join(_hex(frame) for frame in mh_frames.alarm_frames(15, 0x2E)),
                ),
                (
                    "ESRN Alarm Mode countdown in 15 minutes",
                    " / ".join(_hex(frame) for frame in mh_frames.alarm_frames(15, wsilver.ALARM_MODE_CODE)),
                ),
                (
                    "Slot 3 countdown in 15 minutes",
                    " / ".join(_hex(frame) for frame in mh_frames.alarm_frames(
                        15, mh_frames.MULTI_ALARM_SLOTS[3], 3,
                    )),
                ),
                (
                    "Clear countdown slot 3",
                    " / ".join(_hex(frame) for frame in mh_frames.alarm_delete_frames(3)),
                ),
            ),
        ),
        _table(
            ("Normal mattress control", "Property byte"),
            (
                *((
                    mattress_names.get(name, name.replace("_", " ").capitalize()), f"`{code:02X}`"
                ) for name, (code, _) in NORMAL_SETTINGS.items()),
                ("Leg support direction and stop", "`06`"),
                ("Vibration alarm", "`0B`"),
            ),
        ),
    )


BLOCKS = [("docs/beds/ruf-richmat-apps.md", "wsilver-controls", render_wsilver_controls)]
