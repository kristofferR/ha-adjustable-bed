"""DAUPHIN settings and notification records outside the motion codecs."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from . import okin_nframe

type Route = Literal["p1", "p2"]
type MassageControl = Literal["timer", "mode", "head", "foot"]

QUERIES: Final = {
    "p1": {"settings": b"\x00\xb0", "massage": b"\x00\xb0", "alarm": b"\x00\xc0"},
    "p2": {
        "settings": bytes.fromhex("2a0000078100"),
        "massage": bytes.fromhex("2a000002810103"),
        "alarm": bytes.fromhex("2a000003810101"),
        "light": bytes.fromhex("2a0000048100"),
    },
}
_P1_MASSAGE: Final = {"timer": 0x200, "mode": 0x10000000, "head": 0x800, "foot": 0x400}
_P2_MASSAGE: Final = {
    "mode": (0x41, 4, 1),
    "head": (0x4F, 4, 0),
    "foot": (0x53, 4, 0),
}


def clock(route: Route, now: datetime) -> bytes:
    time_fields = (now.day, now.isoweekday(), now.hour, now.minute, now.second)
    day, weekday, hour, minute, second = time_fields
    if route == "p1":
        return okin_nframe.clock(((now.year - 1900) & 255, now.month - 1, day, weekday - 1, hour, minute, second))
    offset = now.utcoffset()
    hours = int(offset.total_seconds() / 3600) if offset else 0
    return bytes((
        0xAA, 0, 0, 3, 1, 8, (now.year - 2000) & 255, now.month,
        day, weekday, hour, minute, second, hours & 255,
    ))


def alarm(route: Route, *, enabled: bool, hour: int, minute: int, days: int, mode: int, soft: int) -> bytes:
    # The app's SleepAlarmCommand.setup writes days and mode before the time.
    if route == "p1":
        return okin_nframe.parameter_record(
            0x05, (days, mode, hour, minute, 0, 1, 1, soft) if enabled else bytes(8), size=7,
        )
    fields = (days, mode, 1, hour, minute, 0, soft) if enabled else bytes(7)
    return bytes((0xAA, 0, 0, 3, 2, 8, 1, *fields))


def massage_step(route: Route, control: MassageControl, previous: int = 0) -> bytes:
    if route == "p1":
        return okin_nframe.frame40(_P1_MASSAGE[control])
    if control == "timer":
        return massage_timer(previous + 1 if previous < 3 else 0)
    _, last, first = _P2_MASSAGE[control]
    return massage_level(control, previous + 1 if previous < last else first)


def massage_timer(step: int) -> bytes:
    code = 0x48 + step if step else 0x41
    return bytes((0xAA, 0, 0, 2, 1, 1, code))


def massage_level(control: Literal["mode", "head", "foot"], level: int) -> bytes:
    code = _P2_MASSAGE[control][0] + level
    return bytes((0xAA, 0, 0, 2, 1, 1, code))


def light(route: Route, enabled: bool, mode: int = 0, channels: bytes = b"") -> bytes:
    if route == "p1":
        return okin_nframe.frame40(0x20000)
    if mode not in (0, 2) or len(channels) != 4:
        raise ValueError("DAUPHIN P2 light writes require a reported mode and four channels")
    return bytes((0xAA, 0, 0, 4, 1, 6, mode, int(enabled))) + channels


def mfp_query(page: int) -> bytes:
    return bytes((0x2A, 0, 0, 5, 0x81, 9, page)) + bytes.fromhex("ffff00002225124b")


@dataclass(frozen=True, slots=True)
class MassageState:
    head: int
    foot: int
    mode: int
    timer: int
    active: bool


@dataclass(frozen=True, slots=True)
class AlarmState:
    hour: int
    minute: int
    days: int
    mode: int
    enabled: bool
    soft: int


@dataclass(frozen=True, slots=True)
class LightState:
    mode: int | None
    on: bool
    channels: bytes


@dataclass(frozen=True, slots=True)
class MfpPage:
    page: int
    next_page: int | None
    light_mode: int | None


def _legacy_level(n: int) -> int:
    quotient, remainder = divmod(n, 3)
    return quotient + remainder + int(n > 1)


def _level(n: int) -> int:
    return n // 3 + 1 if n else 0


def _timer(data: bytes) -> int:
    count = int.from_bytes(data, "little")
    return (count - 1) // 600 + 1 if count > 1 else 0


def parse(route: Route, data: bytes) -> MassageState | AlarmState | LightState | MfpPage | None:
    if route == "p1":
        if len(data) >= 9 and data.startswith(b"\xa5\x0b"):
            count = int.from_bytes(data[4:6], "little")
            return MassageState(
                _legacy_level(data[7] & 15), _legacy_level(data[8]), data[6] if count else 0,
                count // 600 + 1 if count else 0, count != 0,
            )
        if len(data) >= 11 and data.startswith(b"\xa5\x0c"):
            days, mode, hour, minute = data[4:8]
            return AlarmState(hour, minute, days if days >= 128 else 0, mode,
                              data[9] == 1 and any((days, mode, hour, minute)), data[10])
        return None

    if len(data) >= 8 and data.startswith(b"\x2a\x00\x00\x05\x81\x0e"):
        page, flags = data[6:8]
        mode = (0 if data[12] == 1 else 2) if page == 1 and len(data) >= 13 and data[12] else None
        return MfpPage(page, page + 1 if page < 255 and flags & page != page else None, mode)
    if len(data) >= 12 and data.startswith(b"\x2a\x00\x00\x04\x81\x06"):
        return LightState(data[6] if data[6] in (0, 2) else None, data[7] != 0, data[8:12])
    if len(data) < 13:
        return None
    if data.startswith(b"\x2a\x00\x00\x02\x81") and data[6] == 3:
        head, foot = _level(data[7] & 15), _level(data[10] & 15)
        timer = max(_timer(data[8:10]), _timer(data[11:13]))
        if timer and (head or foot):
            return MassageState(head, foot, max(data[7] >> 4, data[10] >> 4), timer, True)
        return MassageState(0, 0, 0, 0, False)
    if data.startswith(b"\x2a\x00\x00\x03\x81") and data[6] == 1:
        return AlarmState(
            data[10], data[11], data[7] if data[7] >= 128 else 0,
            data[8], data[9] == 1, data[12],
        )
    return None
