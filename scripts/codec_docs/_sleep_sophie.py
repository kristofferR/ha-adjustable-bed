"""Sleep Sophie 4.0 command and startup tables for the FFFF guide."""

from custom_components.adjustable_bed.codec.ff_frame import BACKGROUND_TAP
from custom_components.adjustable_bed.profiles import sleep_sophie as app
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    offsets = (
        f"+{app.QUERY_DELAY_MS + step * app.QUERY_SPACING_MS} ms" for step in range(5)
    )
    queries = _table(("Group", *offsets), (
        (group, *(_hex(frame) for frame in frames)) for group, frames in app.QUERIES.items()
    ))
    selectors = _table(("Group", "Raw Bluetooth name contains"), (
        (group, ", ".join(tokens))
        for group, tokens in app.NAME_GROUPS
    ))
    refresh = _table(("Action", "Frame"), (("Refresh bed status", _hex(BACKGROUND_TAP)),))
    return _block(refresh, selectors, queries)


BLOCKS = [("docs/beds/ff_frame.md", "sleep-sophie", render)]
