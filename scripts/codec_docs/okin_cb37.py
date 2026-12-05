"""Generate direct Okin CB37 protocol tables."""

from datetime import UTC, datetime

from custom_components.adjustable_bed.codec import okin_cb37 as codec
from custom_components.adjustable_bed.profiles import calma
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    now = datetime(2026, 11, 29, 6, 30, 51, tzinfo=UTC)
    return _block(_table(
        ("Operation", "Frame"),
        ((label, _hex(frame)) for label, frame in (
            ("Raise upper section", codec.motion(1)),
            ("Lower upper section", codec.motion(2)),
            ("Raise lower section", codec.motion(4)),
            ("Lower lower section", codec.motion(8)),
            ("Stop", codec.STOP),
            ("Flat", codec.FLAT),
            ("Read first configuration page", codec.QUERY_CONFIG),
            ("Read software revision", codec.QUERY_SOFTWARE),
            ("Set local clock (Sunday 2026-11-29 06:30:51 UTC)",
                calma.alternate_clock(now, calma.Receiver.CB37, star=False)),
            ("Read alarm", codec.QUERY_ALARM),
            ("Enable alarm at 06:30 Sundays", codec.alarm((0, 9, 0x81), True, 6, 30)),
            ("Disable alarm", codec.alarm((0, 9, 0), False, 0, 0)),
        )),
    ))


BLOCKS = [("docs/beds/okin-cb37.md", "okin-cb37", render)]
