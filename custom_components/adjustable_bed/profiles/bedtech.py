"""BedTech BT9000 controls and timing."""

from collections.abc import Iterable
from math import floor
from typing import TYPE_CHECKING, Final, Literal

from ..codec import cheerssleep as wire
from ..const import BEDTECH_SERVICE_UUID, BEDTECH_WRITE_CHAR_UUID

if TYPE_CHECKING:
    from bleak.backends.service import BleakGATTService

BT9000: Final = "bt9000"
REFRESH_MS: Final = 100

# Keep the frame actuators' joint commands distinct from their individual keys.
MOTION: Final = {
    "headUp": "00000001",
    "headDown": "00000002",
    "footUp": "00000004",
    "footDown": "00000008",
    "pillowUp": "00000400",
    "pillowDown": "00000800",
    "lumbarUp": "00000010",
    "lumbarDown": "00000020",
    "frameFrontUp": "00000040",
    "frameFrontDown": "00000080",
    "frameRearUp": "00000100",
    "frameRearDown": "00000200",
    "frameBothUp": "00000140",
    "frameBothDown": "00000280",
}

KEYS: Final = {
    "presetFlat": "08000000",
    "presetZeroG": "00001000",
    "presetAntiSnore": "00008000",
    "massageOn": "0000003c",
    "headMassageUp": "00000303",
    "footMassageUp": "00000c03",
    "massageMode": "00080000",
    "lightToggle": "00020000",
    "memory1": "ee02050805000000c0",
    "memory1Save": "ee02050605000000c0",
    "memory2": "ee02050806000000c0",
    "memory2Save": "ee02050606000000c0",
}

MEDIA_KEYS: Final = {"prev": "0000000f", "playPause": "000000c3", "next": "00000033"}
AUDIO_ACTIONS: Final = {"audioPrevious": "prev", "audioPlayPause": "playPause", "audioNext": "next"}
SWITCH_AUDIO: Final = "00000c0c"

AudioChannel = Literal["music", "bass", "massage"]
_CHANNELS: Final[dict[AudioChannel, int]] = {"music": 1, "bass": 2, "massage": 3}


def command(token: str) -> bytes:
    """Map the app's key and memory tokens onto the shared EE carrier."""
    data = bytes.fromhex(token)
    if len(data) == 4:
        return wire.normal(int.from_bytes(data, "big"))
    # Memory tokens store the full setting frame around their three arguments.
    return wire.setting(data[3], data[4], data[5], data[6])


def _byte(value: float) -> int:
    return max(0, min(255, floor(value + 0.5)))


def rgb(red: float, green: float, blue: float) -> bytes:
    return wire.setting(5, _byte(red), _byte(green), _byte(blue))


def brightness(level: float) -> bytes:
    return wire.setting(0x0A, _byte(level))


def audio_step(percent: float) -> int:
    return _byte(percent * 90 / 100)


def audio_level(channel: AudioChannel, percent: float) -> bytes:
    return wire.setting(0x0B, _CHANNELS[channel], audio_step(percent))


def audio_percent(level: int) -> int:
    return min(100, floor(level * 100 / 90 + 0.5))


def matches_gatt(services: Iterable[BleakGATTService], variant: str | None) -> bool:
    """Verify the selected wire route using GATT roles alone."""
    modern = variant == BT9000
    service_uuid = wire.SERVICE if modern else BEDTECH_SERVICE_UUID
    write_uuid = wire.WRITE if modern else BEDTECH_WRITE_CHAR_UUID
    for service in services:
        if service.uuid.lower() != service_uuid:
            continue
        roles = {char.uuid.lower(): set(char.properties) for char in service.characteristics}
        allowed = roles.get(write_uuid, set())
        if "write" not in allowed:
            continue
        if modern:
            if roles.get(wire.NOTIFY, set()) & {"notify", "indicate"}:
                return True
        elif variant in (None, "auto") or "write-without-response" in allowed:
            return True
    return False
