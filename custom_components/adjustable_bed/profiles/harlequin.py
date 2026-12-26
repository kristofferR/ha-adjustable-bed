"""The ordinary Harlequin adjustable mattress app routes."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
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
MASSAGE_REFRESH_SECONDS: Final = 0.3
ANTI_SNORE_REFRESH_SECONDS: Final = 0.3
SENSITIVITY_REFRESH_SECONDS: Final = 0.2
OKIN_STOP_WORD: Final = 0x03
OKIN_STATUS_QUERIES: Final = (okin_nframe.request(0xB0), okin_nframe.request(0xC0))
XIAOBAO_STATUS_QUERIES: Final = (xiaobao.MASSAGE_QUERY, xiaobao.BOX_ALARM_QUERY)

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
XIAOBAO_MASSAGE: Final = {"on": 0x40, "off": 0x41}
XIAOBAO_SPLIT_MASSAGE_CYCLES: Final = {"intensity": 1, "timer": 2, "mode": 3}
SAVE_SELECTORS: Final = {
    "zero_g": 0x21, "reading": 0x22, "tv": 0x23, "anti_snore": 0x24,
    "memory_1": 0x25, "memory_2": 0x26,
}
WAKE_ACTIONS: Final = {"zero_g": 1, "flat": 9, "memory_1": 5, "memory_2": 6, "massage": 8}
WAKE_NAMES: Final = {code: action for action, code in WAKE_ACTIONS.items()}
LEVELS: Final = {"low": 1, "medium": 2, "high": 3}
SLOW_PWM: Final = {"low": 30, "medium": 50, "high": 70}
SLOW_PWM_OFFSET: Final = 25
SLOW_PWM_SLIDER_MAX: Final = 55
SLOW_TIMER: Final = 10


@dataclass(frozen=True, slots=True)
class HarlequinProfile:
    label: str
    name_prefix: str
    selector: int
    model: int
    sleep: bool = False
    split: bool = False
    double: bool = False

    @property
    def split_sleep(self) -> bool:
        return self.sleep and self.split

    def position(self, word: int, side: int = 1) -> bytes:
        selector = side if self.split else 0
        return xiaobao.position(word, selector) if self.sleep else okin_nframe.frame40(word, selector)

    def stop(self, side: int = 1) -> bytes:
        return xiaobao.stop(side if self.split else 0) if self.sleep else self.position(OKIN_STOP_WORD, side)

    def recall(self, key: str, side: int = 1) -> bytes:
        word, slot = PRESETS[key]
        return xiaobao.recall(slot, side if self.split else 0) if self.sleep else self.position(word, side)

    def stretch(self, side: int = 1) -> bytes:
        return xiaobao.stretch(side if self.split else 0) if self.sleep else self.position(0x80000000, side)

    @property
    def massage_needs_levels(self) -> bool:
        """This receiver takes a new level, where the others take a key that steps it."""
        return self.sleep and not self.split

    def massage(
        self, action: str, side: int = 1, levels: xiaobao.MassageLevels = xiaobao.MASSAGE_OFF,
    ) -> bytes:
        if self.sleep and action in XIAOBAO_MASSAGE:
            return xiaobao.massage(XIAOBAO_MASSAGE[action], side if self.split else 0)
        if self.massage_needs_levels:
            return xiaobao.massage_step(action, levels)
        if self.split_sleep:
            return xiaobao.split_massage_cycle(side, XIAOBAO_SPLIT_MASSAGE_CYCLES[action])
        if self.split and action in ("head", "foot"):
            side = 1 if action == "head" else 2
        return self.position(OKIN_MASSAGE[action], side)

    def alarm_close(self, side: int = 1) -> bytes:
        if self.sleep:
            return xiaobao.alarm((0,) * 7, side if self.split else 0)
        return okin_nframe.alarm((0, 0, 0, 0, 0, 0, side if self.split else 0), reserved=0)

    def alarm_setup(self, hour: int, minute: int, repeat: int, wake: int, flag: bool, side: int = 1) -> bytes:
        if self.sleep:
            return xiaobao.alarm((repeat, wake, 1, hour, minute, 0, int(flag)), side if self.split else 0)
        return okin_nframe.alarm(
            (repeat, wake, hour, minute, 0, 1, side if self.split else 1), reserved=int(flag),
        )

    def alarm_status(self, data: bytes, side: int = 1) -> xiaobao.AlarmStatus | None:
        if self.sleep:
            return xiaobao.alarm_status(data)
        # The split receiver answers with both sides, the right one seven bytes on.
        start = 11 if self.split and side == 2 else 4
        if len(data) < start + (6 if self.split else 7) or not data.startswith(b"\xa5\x0c"):
            return None
        return xiaobao.AlarmStatus(
            xiaobao.alarm_days(data[start]), data[start + 1], data[start + 2], data[start + 3],
            # The app takes an enabled record that is empty for no alarm.
            data[start + 5] == 1 and any(data[start:start + 4]), not self.split and data[start + 6] == 1,
        )

    def save(self, key: str, side: int = 1) -> bytes:
        """Encode a save for the sleep-model gesture."""
        return xiaobao.save(SAVE_SELECTORS[key], side if self.split else 0)

    @property
    def status_queries(self) -> tuple[bytes, bytes]:
        return XIAOBAO_STATUS_QUERIES if self.sleep else OKIN_STATUS_QUERIES

    def alarm_query(self, side: int) -> bytes:
        return xiaobao.alarm_query(side) if self.split_sleep else self.status_queries[1]

    def clock_frame(self, now: datetime) -> bytes:
        year = (now.year - 2000) & 0xFF
        fields = (now.day, now.isoweekday(), now.hour, now.minute, now.second)
        if self.sleep:
            offset = now.utcoffset()
            zone = int(offset.total_seconds() / 3600) if offset is not None else 0
            return xiaobao.clock((year, now.month, *fields, zone & 0xFF))
        # The app counts months from zero on Okin 24, but not on its split driver.
        return okin_nframe.clock((year, now.month if self.split else now.month - 1, *fields))


PROFILES: Final = {
    "okin24": HarlequinProfile("Okin 24", "smartbed", 0x02, 6),
    "okin24_split": HarlequinProfile("Okin 24 Split", "smartbed", 0x04, 7, split=True),
    "xiaobao": HarlequinProfile("XiaoBao", "sleepbt", 0x86, 10135, sleep=True, double=True),
    "xiaobao_single": HarlequinProfile("XiaoBao Single", "sleepbt", 0x88, 10137, sleep=True),
    "xiaobao_split": HarlequinProfile(
        "XiaoBao Split", "sleepbt", 0x89, 10138, sleep=True, split=True, double=True,
    ),
}
CHOICES: Final = {key: profile.label for key, profile in PROFILES.items()}


def alarm_repeat(weekdays: tuple[int, ...], now: datetime, hour: int, minute: int) -> int:
    """Sunday is bit zero and bit 7 repeats; a one-time alarm is the next day's bit alone."""
    if weekdays:
        return 0x80 | sum(1 << ((day + 1) % 7) for day in set(weekdays))
    today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    target = now if today.timestamp() >= now.timestamp() else now + timedelta(days=1)
    return 1 << (target.isoweekday() % 7)


def matches_receiver(
    profile: HarlequinProfile, name: str | None, manufacturer: Mapping[int, bytes]
) -> bool:
    """Require the route's platform name and positive model selector."""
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
