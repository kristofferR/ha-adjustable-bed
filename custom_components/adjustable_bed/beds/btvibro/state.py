"""What Home Assistant last sent a BTvibro unit, which never reports anything."""

from __future__ import annotations

from typing import Final

from ...controller_state import StateKey

AUTOMATIC: Final = StateKey[bool | None]("btvibro_automatic")
TURBO: Final = StateKey[bool | None]("btvibro_turbo")
SLEEP: Final = StateKey[bool | None]("btvibro_sleep")
SOUND: Final = StateKey[bool | None]("btvibro_sound")
SIDES: Final = {
    side: StateKey[bool | None](f"btvibro_{side}_side") for side in ("left", "right")
}
MOTORS: Final = {
    pair: StateKey[bool | None](f"btvibro_{pair}_massage") for pair in ("upper", "lower")
}
DYNAMIC: Final = StateKey[int | None]("btvibro_dynamic")
PROGRAM: Final = StateKey[int | None]("btvibro_program")
QUANTUM: Final = StateKey[str | None]("btvibro_quantum")
LIGHT: Final = StateKey[str | None]("btvibro_light")
HEAT: Final = StateKey[str | None]("btvibro_heat")
HEAT_SIDE: Final = StateKey[str | None]("btvibro_heat_side")
# When Home Assistant ends the session, in seconds since the epoch.
MASSAGE_END: Final = StateKey[float | None]("btvibro_massage_end")
HEAT_END: Final = StateKey[float | None]("btvibro_heat_end")
