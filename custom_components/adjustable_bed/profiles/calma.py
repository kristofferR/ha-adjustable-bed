"""Accepted controls and discovery signature from Calma 1.0.1."""

from collections.abc import Mapping
from datetime import datetime
from types import MappingProxyType
from typing import Final

from ..alarm import AlarmRequest
from ..codec import okin_nframe as codec
from ..execution import STREAM_HOLD

TICK_MS: Final = 100
TAP_MS: Final = 400
SAVE_ATTEMPTS: Final = 55
ALARM_QUERY_DELAY: Final = 0.5
ALARM_VERIFY_TIMEOUT: Final = 5.0
NOTIFICATION_DUPLICATE_WINDOW: Final = 0.2
STOP: Final = 0
MOVEMENT: Final = MappingProxyType({
    "motor_1_out": 1,
    "motor_1_in": 2,
    "motor_2_out": 4,
    "motor_2_in": 8,
})
PRESETS: Final = MappingProxyType({
    "flat": 0x08000000,
    "memory_1": 0x00010000,
    "memory_2": 0x00040000,
    "zero_g": 0x00001000,
    "anti_snore": 0x00008000,
    "tv": 0x00004000,
})
RESET_MEMORY: Final = 0x08001000
LIGHT_TOGGLE: Final = 0x00020000
LIGHT_QUERY: Final = codec.request(0xB0)
ALARM_QUERY: Final = codec.request(0xC0)
WAKE_ACTIONS: Final = MappingProxyType({
    "flat": 9,
    "memory_1": 5,
    "memory_2": 6,
    "zero_g": 1,
    "anti_snore": 4,
    "tv": 3,
})
EXECUTION: Final = STREAM_HOLD
_DOT_IDS: Final = frozenset({b"\x00\x00", b"\x00\x01", b"\x00\x31", b"\x00\x02", b"\x00\x04"})


def receiver_name(advertised_name: str | None, platform_name: str | None) -> str:
    """Resolve the current names as the app does, before normalizing for classification."""
    if not isinstance(platform_name, str):
        platform_name = None
    if not isinstance(advertised_name, str):
        advertised_name = None
    name = advertised_name or platform_name or ""
    if platform_name and platform_name.startswith(name):
        name = platform_name
    return name.upper()


def is_other_receiver(name: str) -> bool:
    """Keep proven non-P1 receiver names off the Calma command route."""
    return name.startswith(("SMARTBED94", "STAR25"))


def matches_advertisement(manufacturer_data: Mapping[int, bytes], name: str = "") -> bool:
    """Look for complete DOT identifiers under any company ID."""
    if is_other_receiver(name):
        return False
    embedded = name.startswith("SMARTBED")
    return any(
        (b"DOT" + selector in payload if embedded else payload.startswith(b"DOT" + selector))
        for payload in manufacturer_data.values()
        for selector in _DOT_IDS
    )


def clock_frame(now: datetime) -> bytes:
    """Encode the local clock, with Sunday as day zero."""
    return codec.clock((
        (now.year - 2000) & 0xFF, now.month, now.day, now.isoweekday() % 7,
        now.hour, now.minute, now.second,
    ))


def alarm_repeat(weekdays: tuple[int, ...]) -> int:
    """Map Home Assistant's weekdays to the receiver's Sunday-first mask."""
    days = sum(1 << ((day + 1) % 7) for day in set(weekdays))
    return days | 0x80 if days else 0


def alarm_frame(request: AlarmRequest, cached: codec.CalmaAlarmReport | None) -> bytes:
    """Encode the only alarm slot, carrying handset fields through on disable."""
    if request.enabled:
        fields = (
            alarm_repeat(request.weekdays),
            WAKE_ACTIONS[request.wake_action],
            request.hour, request.minute,
        )
    else:
        fields = (cached.repeat, cached.wake, cached.hour, cached.minute) if cached else (0, 0, 0, 0)
    return codec.alarm((*fields, 0, int(request.enabled), 0))
