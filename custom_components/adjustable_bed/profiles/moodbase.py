"""MoodBase's HHC layout, command fields and independent Bluetooth name flags."""

from collections.abc import Iterable
from typing import ClassVar, Final

from ..codec import motomotion
from ..const import BED_TYPE_MOODBASE
from .bedgear import eligible
from .hhc_layout import HhcLetterLayout

LAYOUT_EXAMPLES: Final = (
    "15",
    "35",
    "E1",
    "81",
    "51",
    "44",
    "91",
    "13",
    "71",
    "61",
    "D1",
    "34",
    "23",
    "01",
    "97",
    "25",
    "55",
    "65",
    "75",
    "95",
    "96",
    "98",
    "41",
    "42",
    "43",
    "31",
    "32",
    "11",
    "12",
    "21",
    "22",
    "45",
    "85",
    "C1",
    "B1",
    "Z4",
)

SERVICE_MARKER: Final = "ffe0"
CHARACTERISTIC_MARKER: Final = "ffe1"
CHARACTERISTIC_UUID: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
CARRIER_SERVICE_UUID: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
COLOR_COMMANDS: Final = (315, 316, 317)
COLOR_INTERVAL_MS: Final = 100
SETTINGS_DELAY_MS: Final = 50
TIMER_COMMAND: Final = 319
SYNC_MODE_COMMAND: Final = 33049
SYNC_ENABLE: Final = 12
SYNC_DISABLE: Final = 15
SAVE_SNORE: Final = "W"
TIMER_DEFAULT_MINUTES: Final = 10
TIMER_MAX_MINUTES: Final = 23 * 60 + 59
# The sound page's sliders, Volume, Treble, Bass and Vibration, all span 0-22.
SOUND_LEVEL_MAX: Final = 22
SOUND_CHANNELS: Final = ("M", "T", "B", "V")
# Treble, bass and vibration each sound mode sends. Custom's are the user's own,
# saved by the app, and these are its first values.
SOUND_MODES: Final = {
    "custom": (11, 11, 11),
    "vocal": (10, 5, 5),
    "cinema": (18, 16, 15),
    "entertainment": (15, 19, 17),
}
# The volume a sound mode sends until Volume is set on the connection.
SOUND_VOLUME_DEFAULT: Final = 0


def receiver_hint(name: str | None, service_uuids: list[str]) -> bool:
    """Corroborate the shared HHC carrier, without identifying a companion app."""
    return eligible(name) and any(SERVICE_MARKER in uuid.lower() for uuid in service_uuids)


def lighting_frame(command: int, value: int) -> bytes:
    """MoodBase puts the value in the first decimal field."""
    return motomotion.ascii_command(value, command)


def sound_frame(levels: Iterable[tuple[str, float]], *, wrapped: bool) -> bytes:
    """One write carrying each channel's level in turn, as the sound page sends it."""
    text = "".join(
        motomotion.music_command(channel, level).decode("ascii") for channel, level in levels
    )
    frame = motomotion.short_transport(text, wrapped=wrapped)
    assert frame is not None  # Sound text is never empty or the status query.
    return frame


class MoodBaseProfile(HhcLetterLayout):
    key: ClassVar[str] = BED_TYPE_MOODBASE
    panel_d_h_extra = True
    panel_zero_massage_held = False

    @property
    def timer(self) -> bool:
        return self.wrapped

    @property
    def rgb(self) -> bool:
        return self.wrapped and self.char(10) == "D"

    @property
    def music(self) -> bool:
        """The sound page: volume, treble, bass, sound mode and vibration."""
        return self.char(10) == "B"
