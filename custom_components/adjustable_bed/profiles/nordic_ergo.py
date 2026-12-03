"""The Nordic-Ergo 1.0.0 product catalog and wire choices."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from ..codec import richmat as codec
from .dreamsense import Action, DreamSenseProfile

AFEG200: Final = "AFEG200"
AFEG300: Final = "AFEG300"
SCAN_WORDS: Final = ("QRRM", "TQRN", "TRRN")
TICK_MS: Final = 100

TRANSPORTS: Final[tuple[codec.TransportKey, ...]] = ("n1", "w1", "w2", "w3", "w4", "w5")
ROUTES: Final = tuple(
    (route.service_uuid, route.write_uuid, route.single)
    for key in TRANSPORTS
    for route in (codec.TRANSPORTS[key],)
)


@dataclass(frozen=True, slots=True)
class NordicErgoProfile(DreamSenseProfile):
    @property
    def key(self) -> str:
        return "nordic_ergo_" + self.product

    def frame(self, code: int, *, single: bool, side: int = 0, action: str = "") -> bytes:
        if not single and action in codec.FUNCTION_PREFIXES:
            return codec.frame(*codec.FUNCTION_PREFIXES[action])
        return codec.encode("nordic" if single else "wilinke", code)


_MOTION: Final = (
    Action("HeadUp", 0x24, None, True, True, 0),
    Action("HeadDown", 0x25, None, True, True, 0),
    Action("FootUp", 0x26, None, True, True, 0),
    Action("FootDown", 0x27, None, True, True, 0),
    Action("HeadAndFootUp", 0x29, None, True, True, 0),
    Action("HeadAndFootDown", 0x2A, None, True, True, 0),
    Action("MotorReset", 0x31, None, False, False, 0),
)
_PRESETS: Final = (
    Action("AntiSnoring", 0x46, 0x69, False, False, 0),
    Action("ZeroGravity", 0x45, 0x66, False, False, 0),
    Action("LoungePosition", 0x59, 0x65, False, False, 0),
    Action("TVPosition", 0x58, 0x64, False, False, 0),
    Action("MemoryPosition1", 0x2E, 0x2B, False, False, 0),
)
_ACCESSORIES: Final = (
    Action("BedLight", 0x3C, None, False, False, 0),
    Action("MassageHeadInstensityStrengthen", 0x4C, None, False, False, 0),
    Action("MassageFootInstensityStrengthen", 0x4E, None, False, False, 0),
    Action("MassageModeChange", 0x48, None, False, False, 0),
    Action("MassageModeAllOff", 0x5E, None, False, False, 0),
    Action("Massage10MinuteTimer", 0x5F, None, False, False, 0),
    Action("Massage20MinuteTimer", 0x63, None, False, False, 0),
    Action("Massage30MinuteTimer", 0x61, None, False, False, 0),
)
PROFILES: Final = {
    AFEG200: NordicErgoProfile(
        AFEG200,
        "TQRN",
        True,
        _MOTION + _PRESETS,
        {preset.action: preset.code for preset in _PRESETS},
        clock=True,
        repeat=False,
        light=False,
        vibration=False,
        side=False,
        split=False,
    ),
    AFEG300: NordicErgoProfile(
        AFEG300,
        "TRRN",
        True,
        _MOTION + tuple(p for p in _PRESETS if p.action != "LoungePosition") + _ACCESSORIES,
        {},
        clock=False,
        repeat=False,
        light=False,
        vibration=False,
        side=False,
        split=False,
    ),
}
CHOICES: Final = {product: product for product in PROFILES}
PROBES: Final = ("deviceFunctionItemCheckClock", "deviceFunctionItemCheckLight")


def clock_frames(now: datetime) -> tuple[bytes, bytes]:
    """The app samples local time and takes the first eight epoch hex digits."""
    return codec.time_sync(now, build=codec.record_20_len, first_hex=True)


def alarm_minutes(now: datetime, hour: int, minute: int) -> int:
    """Compare local calendar minutes as timestamps and roll forward 86400 seconds."""
    # The app constructs both local times from calendar fields, selecting the first fold.
    local_minute = now.replace(second=0, microsecond=0, fold=0)
    target = local_minute.replace(hour=hour, minute=minute)
    seconds = int(target.timestamp() - local_minute.timestamp())
    if int(seconds / 60) <= 0:
        seconds += 86400
    return int(seconds / 60)


def remaining_alarm_minutes(
    reference: datetime, now: datetime, hour: int, minute: int
) -> int | None:
    """Return the remaining whole-minute countdown to the app's chosen occurrence."""
    requested = alarm_minutes(reference, hour, minute)
    if requested <= 0:
        return None

    # The fold rule chooses the original duration. Count elapsed time on the
    # real timeline, including both passes through a repeated hour.
    requested_at = reference.replace(second=0, microsecond=0).timestamp()
    submitted_at = now.replace(second=0, microsecond=0).timestamp()
    remaining, seconds = divmod(requested * 60 - (submitted_at - requested_at), 60)
    if seconds or not 1 <= remaining <= 0xFFFF:
        return None
    return int(remaining)
