"""Only app-consumed bed state. Sleep fields retain unproven raw units."""

from typing import Final, Literal

from ...controller_state import StateKey

HEAD: Final = StateKey[int | None]("cheerssleep_head_massage")
FOOT: Final = StateKey[int | None]("cheerssleep_foot_massage")
MODE: Final = StateKey[int | None]("cheerssleep_massage_mode")
SONIC_LEVEL: Final = StateKey[int | None]("cheerssleep_sonic_level")
VOLUME: Final = StateKey[int | None]("cheerssleep_volume")
BASS: Final = StateKey[int | None]("cheerssleep_bass")
# AS music page: D0 byte 9 is 1 while the speaker plays.
PLAYING: Final = StateKey[bool | None]("cheerssleep_playing")
FOOT_LIGHT: Final = StateKey[bool | None]("cheerssleep_foot_light")
POSITION_LIGHT: Final = StateKey[bool | None]("cheerssleep_position_light")
MUSIC_MODE: Final = StateKey[bool | None]("cheerssleep_music_mode")
BLUETOOTH_AUDIO: Final = StateKey[bool | None]("cheerssleep_bluetooth_audio")
# Snore flags and the gatem/gateo fields have no proven meaning, so they stay unexposed.
SLEEP_FIELDS: Final = ("on_bed", "asleep", "heart", "breath", "snore_count", "snore_power")
SIDES: Final[tuple[Literal["left", "right"], ...]] = ("left", "right")
SLEEP_KEYS: Final[dict[str, dict[str, StateKey[int | bool | None]]]] = {
    side: {name: StateKey[int | bool | None](f"cheerssleep_{side}_{name}") for name in SLEEP_FIELDS}
    for side in SIDES
}
