"""Accepted controls and discovery signature from Calma 1.0.1."""

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Literal

from ..alarm import AlarmRequest
from ..codec import okin_5a, okin_cb37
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
CB24_ROUTE: Final = "cb24"


class Receiver(StrEnum):
    CB254202 = "cb254202"
    CB25_STAR = "cb25_star"
    CB254257 = "cb254257"
    CB2554_KNEADING = "cb2554_kneading"
    CB37 = "cb37"
    F23_STAR = "f23_star"
    ELEVATE = "elevate"

    @property
    def alarms(self) -> bool:
        return self in (self.CB254202, self.CB25_STAR, self.CB37)

    @property
    def needs_revision(self) -> bool:
        return self is not self.CB37


def snapshot_route(snapshot: object) -> Receiver | Literal["cb24"] | None:
    """Identify a receiver from a completed Calma startup's snapshot."""
    if not isinstance(snapshot, Mapping):
        return None
    route = snapshot.get("receiver")
    if route == CB24_ROUTE:
        return CB24_ROUTE
    return next((receiver for receiver in Receiver if receiver.value == route), None)


_RECEIVER_PREFIXES: Final = (
    (Receiver.CB254202, ("STAR254202", "STAR254201")),
    (Receiver.CB254257, ("STAR254257",)),
    (Receiver.CB2554_KNEADING, ("STAR255402", "STAR255403")),
    (Receiver.F23_STAR, ("STAR254205", "STAR255401", "STAR254203")),
    (Receiver.CB25_STAR, ("STAR25",)),
    (Receiver.ELEVATE, ("ELEVATE",)),
)


def alternate_receiver(name: str) -> Receiver | None:
    """Classify Calma's generic connection scan, in its prefix order."""
    if name.startswith("SMARTBED"):
        suffix = name.removeprefix("SMARTBED")
        if (
            suffix.startswith(("94", "A2", "E4"))
            or suffix.startswith("7") and not suffix.startswith(("7404", "7405"))
            or suffix[:1] in {"B", "C", "D"} and suffix[1:2] in {"1", "2", "4", "6"}
        ):
            return Receiver.CB37
    return next((route for route, prefixes in _RECEIVER_PREFIXES if name.startswith(prefixes)), None)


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


def matches_advertisement(manufacturer_data: Mapping[int, bytes], name: str = "") -> bool:
    """The app's picker offers only the original CB24 Dot receiver."""
    if alternate_receiver(name) is not None:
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


def alternate_clock(now: datetime, receiver: Receiver, *, star: bool) -> bytes:
    if receiver is Receiver.CB37:
        offset = now.utcoffset()
        return okin_cb37.clock((
            (now.year - 2000) & 0xFF, now.month, now.day, now.isoweekday(),
            now.hour, now.minute, now.second,
        ), int(offset.total_seconds() / 3600) if offset is not None else 0)
    # The app subtracts 2000 from the year twice.
    fields = (
        (now.year - 4000) & 0xFF, now.month, now.day, now.isoweekday(),
        now.hour, now.minute, now.second,
    )
    return okin_5a.clock(fields) if star else codec.unprefixed_clock(fields)


def alternate_motion(receiver: Receiver, control: str, *, star: bool) -> bytes:
    if receiver is Receiver.CB37:
        if control == "stop":
            return okin_cb37.STOP
        if control == "flat":
            return okin_cb37.FLAT
        return okin_cb37.motion(MOVEMENT[control])
    if receiver is Receiver.ELEVATE or star:
        if control == "stop":
            return okin_5a.STOP
        if control == "flat":
            return okin_5a.command(0x46 if receiver is Receiver.ELEVATE else 0x10)
        first_key = 0x40 if receiver is Receiver.ELEVATE else 0
        return okin_5a.command(first_key + MOVEMENT[control].bit_length() - 1)
    if control == "stop":
        return codec.frame40(STOP)
    return codec.frame40(PRESETS["flat"] if control == "flat" else MOVEMENT[control])
