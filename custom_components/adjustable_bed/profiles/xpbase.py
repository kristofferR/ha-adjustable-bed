"""+XP BASE 1.0.1 (10100) layouts, timings and settings on Richmat 6E."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from ..beds.catalog_buttons import MUSIC_KEYS
from ..codec import richmat as codec
from .dreamsense import LABELS, Action, DreamSenseProfile

SCAN_WORDS: Final = (
    "QRRM",
    "MlRM",
    "COOL",
    "Cool",
    "MPE_",
    "209A05",
    "208A14",
    "200U",
    "FC200",
    "200I",
    "200i",
    "400I",
    "400i",
    "800I",
    "800i",
    "L&P-",
    "L&P ",
    "BED-",
    "UaRM",
    "FMRM",
    "FNRM",
)
TRANSPORTS: Final[tuple[codec.TransportKey, ...]] = ("n1", "w1", "w2", "w3", "w4", "w5")
ROUTES: Final = tuple(
    (route.service_uuid, route.write_uuid, route.single)
    for key in TRANSPORTS
    for route in (codec.TRANSPORTS[key],)
)
TICK_MS: Final = 100
LONG_MS: Final = 3000
PROBE_MS: Final = 300
EXPIRY_MS: Final = 500
COLOR_GATE_S: Final = 0.1
DURATION_DELAY_MS: Final = 200
DURATIONS: Final = {"Always on": 0, **{f"{n} min": n * 60 for n in range(1, 16)}}
WHITE: Final = (255, 255, 255)
PROBES: Final = ("CheckClock", "CheckLight")


@dataclass(frozen=True, slots=True)
class Product(DreamSenseProfile):
    default_seconds: int = 300

    @property
    def key(self) -> str:
        return "xpbase_" + self.product


@dataclass(frozen=True, slots=True)
class Key(Action):
    @property
    def label(self) -> str:
        if self.action == "ControlBoxLock":
            return "Bed lock (short press)"
        if self.action == "MusicSwitchSoundTrack":
            return "Switch music soundtrack"
        return MUSIC_KEYS[self.code] if self.code in MUSIC_KEYS else LABELS[self.action]


_PRESETS: Final = (
    Key("ZeroGravity", 0x45, 0x66, False, False, LONG_MS),
    Key("AntiSnoring", 0x46, 0x69, False, False, LONG_MS),
    Key("MemoryPosition1", 0x2E, 0x2B, False, False, LONG_MS),
)
_SHARED: Final = (
    Key("HeadUp", 0x24, None, True, True, 0),
    Key("HeadDown", 0x25, None, True, True, 0),
    Key("FootUp", 0x26, None, True, True, 0),
    Key("FootDown", 0x27, None, True, True, 0),
    *_PRESETS,
    Key("ControlBoxLock", 0xD9, 0x84, False, False, LONG_MS),
    Key("MotorReset", 0x31, None, False, True, 0),
    Key("BedLight", 0x3C, None, False, True, 0),
    Key("MassageHeadInstensityStrengthen", 0x4C, None, False, True, 0),
    Key("MassageFootInstensityStrengthen", 0x4E, None, False, True, 0),
    Key("MassageModeChange", 0x48, None, False, True, 0),
    Key("MassageModeAllOff", 0x5E, None, False, True, 0),
    Key("Massage10MinuteTimer", 0x5F, None, False, True, 0),
    Key("Massage20MinuteTimer", 0x63, None, False, True, 0),
    Key("Massage30MinuteTimer", 0x61, None, False, True, 0),
    Key("MusicPreviousSong", 0xD2, None, False, True, 0),
    Key("MusicNextSong", 0xD3, None, False, True, 0),
    Key("MusicVolumuUp", 0xD4, None, False, True, 0),
    Key("MusicVolumuDown", 0xD5, None, False, True, 0),
    Key("MusicShakeMode", 0xD6, None, False, True, 0),
    Key("MusicPausePlay", 0xD7, None, False, True, 0),
    Key("MusicBlueToothSwitch", 0xD8, None, False, True, 0),
)
PROFILES: Final = {
    "FMRM": Product(
        "FMRM",
        "FMRM",
        True,
        _SHARED,
        {},
        clock=False,
        repeat=False,
        light=True,
        vibration=False,
        side=False,
        split=False,
        default_seconds=900,
    ),
    "FNRM": Product(
        "FNRM",
        "FNRM",
        True,
        (*_SHARED, Key("MusicSwitchSoundTrack", 0xC4, None, False, True, 0)),
        {preset.action: preset.code for preset in _PRESETS},
        clock=True,
        repeat=False,
        light=True,
        vibration=False,
        side=True,
        split=False,
    ),
}
CHOICES: Final = {key: key for key in PROFILES}


def clock_frames(now: datetime) -> tuple[bytes, bytes]:
    return codec.time_sync(now, build=codec.record_20_len)
