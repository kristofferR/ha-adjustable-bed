"""Generated wire tables for FurniMove app profiles."""

from custom_components.adjustable_bed.beds.furnimove.controller import (
    build_furnimove_command,
    combine_furnimove_commands,
)
from custom_components.adjustable_bed.profiles.dunlopillo_offline import OFFLINE

from ._common import _block, _hex, _table


def _dunlopillo_offline() -> str:
    frames = {row.action: build_furnimove_command(row.keycode) for row in OFFLINE.actions}
    rows = [
        (label, _hex(frames[action]))
        for label, action in (
            ("Back up", "M2Out"), ("Back down", "M2In"),
            ("Legs up", "M3Out"), ("Legs down", "M3In"), ("Flat", "Flat"),
        )
    ]
    for label, suffix in (("Back and legs up", "Out"), ("Back and legs down", "In")):
        frame = combine_furnimove_commands([frames["M2" + suffix], frames["M3" + suffix]])
        assert frame is not None
        rows.append((label, _hex(frame)))
    return _block(_table(("Control", "Bytes"), rows))


BLOCKS = [("docs/beds/furnimove.md", "furnimove-dunlopillo-offline", _dunlopillo_offline)]
