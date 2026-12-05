"""The ordinary Harlequin adjustable mattress app routes."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bluetooth_data_tools import parse_advertisement_data

from ..bluetooth_freshness import async_freshest_raw_advertisements
from ..codec import okin_nframe, xiaobao

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.core import HomeAssistant

MANUFACTURER_ID: Final = 0x59
REFRESH_MS: Final = 300
PRESET_HOLD_LIMIT_MS: Final = 5500
ALARM_REFRESH_SECONDS: Final = 0.3
OKIN_STATUS_QUERIES: Final = (okin_nframe.request(0xB0), okin_nframe.request(0xC0))
XIAOBAO_STATUS_QUERIES: Final = (
    b"\x2a\x00\x00\x02\x81\x01\x03",
    b"\x2a\x00\x00\x03\x81\x01\x01",
)

DIRECTIONS: Final = {"head_up": 1, "head_down": 2, "foot_up": 4, "foot_down": 8}
PRESETS: Final = {
    "flat": (0x08000000, 9),
    "zero_g": (0x00001000, 1),
    "reading": (0x00002000, 2),
    "tv": (0x00004000, 3),
    "anti_snore": (0x00008000, 4),
    "memory_1": (0x00010000, 5),
    "memory_2": (0x00040000, 6),
}
OKIN_MASSAGE: Final = {
    "toggle": 0x100, "timer": 0x200, "foot": 0x400, "head": 0x800, "mode": 0x10000000,
}
XIAOBAO_MASSAGE: Final = {
    "on": 0x40, "off": 0x41, "timer": 1, "mode": 1, "head": 0, "foot": 0,
}
SAVE_SELECTORS: Final = {
    "zero_g": 0x21, "reading": 0x22, "tv": 0x23, "anti_snore": 0x24,
    "memory_1": 0x25, "memory_2": 0x26,
}


@dataclass(frozen=True, slots=True)
class HarlequinProfile:
    label: str
    name_prefix: str
    selector: int
    model: int
    sleep: bool = False

    def position(self, word: int) -> bytes:
        return xiaobao.position(word) if self.sleep else okin_nframe.frame40(word)

    @property
    def stop(self) -> bytes:
        return xiaobao.STOP if self.sleep else okin_nframe.frame40(3)

    def recall(self, key: str) -> bytes:
        word, slot = PRESETS[key]
        return xiaobao.recall(slot) if self.sleep else okin_nframe.frame40(word)

    @property
    def stretch(self) -> bytes:
        return xiaobao.STRETCH if self.sleep else okin_nframe.frame40(0x80000000)

    def massage(self, action: str) -> bytes:
        if self.sleep:
            return xiaobao.massage(XIAOBAO_MASSAGE[action])
        return okin_nframe.frame40(OKIN_MASSAGE[action])

    @property
    def alarm_close(self) -> bytes:
        fields = (0,) * 7
        if self.sleep:
            return xiaobao.alarm(fields)
        return okin_nframe.alarm(fields, reserved=0)

    def save(self, key: str) -> bytes:
        """Encode a save for the sleep-model gesture."""
        return xiaobao.save(SAVE_SELECTORS[key])

    @property
    def status_queries(self) -> tuple[bytes, bytes]:
        return XIAOBAO_STATUS_QUERIES if self.sleep else OKIN_STATUS_QUERIES

    def clock_frame(self, now: datetime) -> bytes:
        year = (now.year - 2000) & 0xFF
        fields = (now.day, now.isoweekday(), now.hour, now.minute, now.second)
        if self.sleep:
            offset = now.utcoffset()
            zone = int(offset.total_seconds() / 3600) if offset is not None else 0
            return xiaobao.clock((year, now.month, *fields, zone & 0xFF))
        return okin_nframe.clock((year, now.month - 1, *fields))


PROFILES: Final = {
    "okin24": HarlequinProfile("Okin 24", "smartbed", 0x02, 6),
    "xiaobao": HarlequinProfile("XiaoBao", "sleepbt", 0x86, 10135, sleep=True),
    "xiaobao_single": HarlequinProfile("XiaoBao Single", "sleepbt", 0x88, 10137, sleep=True),
}
CHOICES: Final = {key: profile.label for key, profile in PROFILES.items()}


def matches_receiver(
    profile: HarlequinProfile, name: str | None, manufacturer: Mapping[int, bytes]
) -> bool:
    """Require the route's platform name and positive non-split model selector."""
    if name is None or not name.lower().startswith(profile.name_prefix):
        return False
    return _matches_selector(profile, manufacturer.get(MANUFACTURER_ID, b""))


def _matches_selector(profile: HarlequinProfile, value: bytes) -> bool:
    if len(value) >= 7:
        return profile.sleep and value[6] == profile.selector
    return not profile.sleep and len(value) in (5, 6) and value[4] == profile.selector


def _matches_raw_selectors(profile: HarlequinProfile, raw: bytes) -> bool:
    """Check every company field before the parsed dictionary collapses duplicates."""
    found = False
    offset = 0
    while offset < len(raw):
        length = raw[offset]
        end = offset + 1 + length
        if end > len(raw):
            return False
        if (
            length >= 3
            and raw[offset + 1] == 0xFF
            and int.from_bytes(raw[offset + 2:offset + 4], "little") == MANUFACTURER_ID
        ):
            if not _matches_selector(profile, raw[offset + 4:end]):
                return False
            found = True
        offset = end
    return found


def receiver_advertisement(
    hass: HomeAssistant, address: str, variant: str | None,
) -> tuple[str, dict[int, bytes]] | None:
    """Require the selected receiver in the newest packet on the address."""
    profile = PROFILES.get(variant or "")
    if profile is None:
        return None
    receiver = None
    for device_name, raw in async_freshest_raw_advertisements(hass, address):
        if not _matches_raw_selectors(profile, raw):
            return None
        packet = parse_advertisement_data((raw,))
        name = packet.local_name or device_name
        if not name or not matches_receiver(profile, name, packet.manufacturer_data):
            return None
        receiver = name, packet.manufacturer_data
    return receiver
