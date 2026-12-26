"""Morpheus Bed 1.0.0 controls and status on the Okin N-frame codec."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final

from ..alarm import WEEKDAYS
from ..codec import okin_nframe as codec
from ..execution import ExecutionCapabilities

PLATFORM_NAME_PREFIX: Final = "smartbed2"
# The app starts at choice 2 of its map {1: 1, 2: 0, 3: 2} and has no control that changes it.
SELECTOR: Final = 0
REFRESH_MS: Final = 300
RELEASE_MS: Final = 100
MEMORY_TOAST_MS: Final = 6000
MEMORY_HOLD_MS: Final = REFRESH_MS + MEMORY_TOAST_MS
MASSAGE_QUERY_OFFSETS_MS: Final = (300, 600, 900)
STARTUP_MASSAGE_QUERY_MS: Final = 200
CLOCK_REPEAT_MS: Final = 500
ALARM_SCHEDULE: Final = ((0, True), (300, True), (500, False), (600, False), (700, False))
ALARM_ONCE: Final = 0x80
MOTORS: Final = MappingProxyType(
    {"back": ("Head up", "Head down"), "legs": ("Foot up", "Foot down")}
)
PRESETS: Final = MappingProxyType(
    {
        "flat": "Flat",
        "zero_g": "Zero gravity",
        "anti_snore": "Anti-snore",
        "reading": "Reading",
        "tv": "TV",
        "memory_1": "Memory 1",
    }
)
MOTION: Final = MappingProxyType(
    {
        f"{axis}_{direction}": label
        for axis, labels in MOTORS.items()
        for direction, label in zip(("up", "down"), labels, strict=True)
    }
)
HELD_CONTROLS: Final = MappingProxyType(
    {
        **MOTION,
        **PRESETS,
        "light_toggle": "Toggle under-bed light",
    }
)
EXECUTION: Final = ExecutionCapabilities(hold="stream", hold_controls=frozenset(MOTION))

CONTROLS: Final = MappingProxyType(
    {
        "Head up": 0x00000001,
        "Head down": 0x00000002,
        "Foot up": 0x00000004,
        "Foot down": 0x00000008,
        "Flat": 0x08000000,
        "Zero gravity": 0x00001000,
        "Anti-snore": 0x00008000,
        "Reading": 0x00002000,
        "TV": 0x00004000,
        "Memory 1": 0x00010000,
        "Toggle under-bed light": 0x00020000,
        "Cycle massage timer": 0x00000200,
        "Increase massage intensity": 0x00000C00,
        "Decrease massage intensity": 0x01800000,
        "Next massage mode": 0x10000000,
        "Previous massage mode": 0x04000000,
        "Toggle massage": 0x00000100,
        "Reset memory chord": 0x08001000,
    }
)
STOP: Final = codec.frame40(0)
MASSAGE_QUERY: Final = codec.request(0xB0)
ALARM_QUERY: Final = codec.request(0xC0)
WAKE_CODES: Final = MappingProxyType(
    {
        "none": 0,
        "zero_g": 1,
        "reading": 2,
        "tv": 3,
        "anti_snore": 4,
        "memory_1": 5,
        "massage": 8,
        "flat": 9,
    }
)
MASSAGE_HEADER: Final = b"\xa5\x0b\x0e"
ALARM_HEADERS: Final = (b"\xa5\x0c\x0e", b"\xed\x80\x03")


def receiver_confirmed(address: object, confirmed: object) -> bool:
    """Keep an explicit manual app selection bound to the chosen address."""
    return (
        isinstance(address, str)
        and bool(address)
        and isinstance(confirmed, str)
        and address.casefold() == confirmed.casefold()
    )


def control_frame(action: str) -> bytes:
    """Encode a control for the only selector exposed by the app."""
    return codec.frame40(CONTROLS[action], SELECTOR)


def clock_frame(now: datetime) -> bytes:
    """Encode the receiver clock in binary local calendar fields."""
    return codec.clock(
        (
            (now.year - 2000) & 0xFF,
            now.month,
            now.day,
            now.isoweekday() % 7,
            now.hour,
            now.minute,
            now.second,
        )
    )


def alarm_repeat(weekdays: tuple[int, ...]) -> int:
    """Build the editor's repeat byte, with Sunday in the low bit."""
    return ALARM_ONCE | sum(1 << ((day + 1) % 7) for day in set(weekdays))


def alarm_frame(
    weekday_mask: int,
    wake_action: str,
    hour: int,
    minute: int,
    *,
    enabled: bool,
    now: datetime,
) -> bytes:
    """Encode the app switch, resolving the once sentinel to a local weekday."""
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if not 0 <= weekday_mask <= 0xFF:
        raise ValueError("Expected an alarm repeat byte")
    if weekday_mask == ALARM_ONCE:
        weekday = (now.weekday() + 1 + (target <= now)) % 7
        weekday_mask = 1 << weekday
    return codec.alarm(
        (weekday_mask, WAKE_CODES[wake_action], hour, minute, 0, int(enabled), SELECTOR)
    )


@dataclass(frozen=True, slots=True)
class MassageStatus:
    record_id: int
    timer_bucket: int
    intensity: int
    mode: int

    @property
    def active(self) -> bool:
        return self.timer_bucket != 0

    @property
    def timer_minutes(self) -> int:
        """The app's timer setting in minutes."""
        return 10 * self.timer_bucket


@dataclass(frozen=True, slots=True)
class AlarmStatus:
    record_id: int
    repeat: int
    wake_code: int
    hour: int
    minute: int
    enabled: bool

    @property
    def weekdays(self) -> tuple[str, ...]:
        """Read the selected weekdays from a recurring alarm."""
        if self.repeat <= ALARM_ONCE:
            return ()
        return tuple(
            name for day, name in enumerate(WEEKDAYS) if self.repeat & (1 << ((day + 1) % 7))
        )


class StatusParser:
    """Decode received reports without substituting the app's display defaults."""

    def __init__(self, selector: int = SELECTOR) -> None:
        self._selector = selector
        self._parser = codec.SideRecordParser(frozenset((MASSAGE_HEADER, *ALARM_HEADERS)))

    def feed(self, data: bytes) -> MassageStatus | AlarmStatus | None:
        records = self._parser.feed(data)
        if records is None:
            return None
        header, first, second = records
        massage = header == MASSAGE_HEADER
        if 0 in (first[0], second[0]) or first[0] == self._selector:
            record = first
        elif second[0] == self._selector:
            record = second
        elif {first[0], second[0]} == {1, 2} and codec.side_record_fields_match(
            first, second, massage=massage
        ):
            record = first
        else:
            return None

        if massage:
            timer = codec.side_record_timer_bucket(int.from_bytes(record[1:3], "big"))
            # The app shows byte 3 on its MODE button and byte 4 on INTENSITY.
            return MassageStatus(
                record[0], timer, mode=record[3], intensity={3: 2, 6: 3}.get(record[4], record[4])
            )
        if record[1] == 0:
            return None
        return AlarmStatus(*record[:5], record[6] == 1)
