"""Explicit ordinary BLE profile for Sealy Smart Life China."""

from __future__ import annotations

import re
from typing import Final

PREFIXES: Final = ("KSPSBED", "KSSLBED")
REFRESH_MS: Final = 400
PRESET_SAVE_MS: Final = 6400
WRITE_SPACING_S: Final = 0.2
FIRST_POLL_S: Final = 2.0
POLL_INTERVAL_S: Final = 1.0

MOVEMENT: Final = {"back_up": 1, "back_down": 2, "legs_up": 4, "legs_down": 8}
RECALL: Final = {"memory": 0x10000, "tv": 0x4000, "reading": 0x2000}
TAPS: Final = {
    "flat": 0x08000000,
    "pressure_relief": 0x1000,
    "sleep": 0x40000000,
    "pre_relax": 0x08020000,
    "light": 0x20000,
    "leg_massage": 0x400,
    "massage_mode": 0x04000000,
    "massage_timer": 0x200,
}


def receiver_id(selection: object) -> str | None:
    """Resolve a case-sensitive app name or the three stored KSSLBED aliases."""
    if (
        not isinstance(selection, str)
        or re.fullmatch(r"[A-Za-z0-9_.-]+", selection) is None
        or not selection.startswith(PREFIXES)
    ):
        return None
    if selection.startswith("KSSLBED"):
        if selection[7:9] not in ("00", "03", "06", "09"):
            return None
        return f"KSSLBED00{selection[9:]}"
    return selection
