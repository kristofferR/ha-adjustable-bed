"""Mutable sound mixer intent for the family's music page.

L2 Motion, Bedgear, VivaSleep and MoodBase ship the same page: four 0-22
sliders and four sound modes. The apps keep the Custom mode's treble, bass and
vibration in phone storage; the rest of the mixer starts again with each
session. Frames are unwrapped here; the controller applies its writer.
"""

from dataclasses import dataclass, field
from math import isfinite

from ...codec.motomotion import music_command
from ...controller_state import StateKey
from ...errors import invalid

VOLUME = StateKey[int | None]("l2motion_volume")
TREBLE = StateKey[int | None]("l2motion_treble")
BASS = StateKey[int | None]("l2motion_bass")
VIBRATION = StateKey[int | None]("l2motion_vibration")
MODE = StateKey[str | None]("l2motion_sound_mode")
MODES = ("custom", "vocal", "cinema", "entertainment")
CHANNELS = (VOLUME, TREBLE, BASS, VIBRATION)
CHANNEL_NAMES = ("volume", "treble", "bass", "vibration")


@dataclass
class Music:
    volume: int = 11
    mode: str = "custom"
    maps: dict[str, list[int]] = field(
        default_factory=lambda: {
            "custom": [11, 11, 11],
            "vocal": [10, 5, 5],
            "cinema": [18, 16, 15],
            "entertainment": [15, 19, 17],
        }
    )

    def scalar(self, index: int, value: float) -> bytes:
        if not isfinite(value) or not 0 <= value <= 22 or index not in range(4):
            raise ValueError("Choose a sound level from 0 to 22")
        if self.mode != "custom" and index in (1, 2):
            raise invalid("music_custom_mode_required")
        return music_command("MTBV"[index], value)

    def aggregate(self, mode: str) -> bytes:
        """Current volume and the mode's current treble, bass and vibration, as one write."""
        if mode not in MODES:
            raise ValueError("Choose an available sound mode")
        return b"".join(
            music_command(k, v)
            for k, v in zip("MTBV", (self.volume, *self.maps[mode]), strict=True)
        )

    @property
    def custom(self) -> list[int]:
        """The Custom mode's treble, bass and vibration, which the apps store."""
        return list(self.maps["custom"])

    @custom.setter
    def custom(self, levels: list[int]) -> None:
        if len(levels) != 3 or not all(
            isinstance(level, int) and not isinstance(level, bool) and 0 <= level <= 22
            for level in levels
        ):
            raise ValueError("Custom sound levels are three whole numbers from 0 to 22")
        self.maps["custom"] = list(levels)

    def commit_scalar(self, index: int, value: float) -> None:
        if index == 0:
            self.volume = int(value)
        else:
            self.maps[self.mode][index - 1] = int(value)
