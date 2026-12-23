"""Ordinary XiaoBao position, recall, STOP and clock frames."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from . import dauphin


def _prefix(side: int, group: int = 1) -> bytes:
    return bytes((0xAA, side, 0, group))


def position(word: int, side: int = 0) -> bytes:
    """Encode a position key or neutral; a split frame has no suffix byte."""
    suffix = b"" if side else b"\x00"
    return _prefix(side) + b"\x01\x04" + word.to_bytes(3, "little") + suffix


def stop(side: int = 0) -> bytes:
    return _prefix(side) + b"\x02\x00"


def stretch(side: int = 0) -> bytes:
    return _prefix(side, 9) + b"\x01\x08\x00\x00\x00\x80\x00\x00\x00\x00"


STOP: Final = stop()
STRETCH: Final = stretch()


def recall(slot: int, side: int = 0) -> bytes:
    """Encode a recall selector supplied by the app profile."""
    return _prefix(side) + bytes((3, 1, slot))


def save(selector: int, side: int = 0) -> bytes:
    """Encode a preset save selector supplied by the app profile."""
    return _prefix(side) + bytes((5, 1, selector))


def massage(selector: int, side: int = 0) -> bytes:
    """Encode an ordinary massage action."""
    return _prefix(side, 2) + bytes((1, 1, selector))


@dataclass(frozen=True, slots=True)
class MassageLevels:
    """The running massage of a bed without sides; every value is 0 while it is off."""

    timer: int = 0
    mode: int = 0
    head: int = 0
    foot: int = 0


MASSAGE_OFF: Final = MassageLevels()


def massage_step(control: str, levels: MassageLevels) -> bytes:
    """Encode the step after the reported one: past the last, timer and mode go to 1, a zone to off."""
    if control == "timer":
        return dauphin.massage_timer(levels.timer + 1 if levels.timer < 3 else 1)
    if control == "mode":
        return dauphin.massage_level("mode", levels.mode + 1 if levels.mode < 4 else 1)
    if control == "head":
        return dauphin.massage_level("head", levels.head + 1 if levels.head < 4 else 0)
    if control == "foot":
        return dauphin.massage_level("foot", levels.foot + 1 if levels.foot < 4 else 0)
    raise ValueError(f"Unknown massage control {control}")


def massage_levels(data: bytes) -> MassageLevels | None:
    if len(data) < 13 or not data.startswith(b"\x2a\x00\x00\x02\x81") or data[6] != 3:
        return None

    def zone(offset: int) -> tuple[int, int, int]:
        raw = data[offset] & 0x0F
        ticks = int.from_bytes(data[offset + 1:offset + 3], "little")
        return raw // 3 + 1 if raw else 0, data[offset] >> 4, ticks // 600 + 1 if ticks else 0

    (head, head_mode, head_timer), (foot, foot_mode, foot_timer) = zone(7), zone(10)
    timer = max(head_timer, foot_timer)
    if not timer or not (head or foot):
        return MASSAGE_OFF
    return MassageLevels(timer, max(head_mode, foot_mode), head, foot)


def split_massage_cycle(side: int, control: int) -> bytes:
    return _prefix(side, 2) + bytes((5, 3, side, control, 1))


def alarm(fields: Sequence[int], side: int = 0) -> bytes:
    """Encode the one-slot alarm update."""
    if len(fields) != 7:
        raise ValueError("The XiaoBao alarm carries seven field bytes")
    return _prefix(side, 3) + b"\x02\x08\x01" + bytes(fields)


def clock(fields: Sequence[int]) -> bytes:
    """Encode the local date, time and GMT offset supplied by the profile."""
    if len(fields) != 8:
        raise ValueError("The XiaoBao clock frame carries eight date and time bytes")
    return b"\xaa\x00\x00\x03\x01\x08" + bytes(fields)


def box_alarm_record(opcode: int, fields: Sequence[int]) -> bytes:
    """Encode a Box Info clock or alarm record with seven fields."""
    if len(fields) != 7:
        raise ValueError("The Box Info record carries seven field bytes")
    return bytes((0xAA, 0, 0, 3, opcode, 7, *fields))


def alarm_query(side: int = 0) -> bytes:
    return bytes((0x2A, side, 0, 3, 0x81, 1, 1))


BOX_ALARM_QUERY: Final = alarm_query()
MASSAGE_QUERY: Final = b"\x2a\x00\x00\x02\x81\x01\x03"
STATE_QUERY: Final = b"\x2a\x00\x00\x07\x81\x00"
MFP_QUERY: Final = b"\x2a\x00\x00\x05\x81\x09\x00\xff\xff\x00\x00\x22\x25\x12\x4b"


def anti_snore(mode: int, strength: int, pwm: int, timer: int) -> bytes:
    return _prefix(0, 7) + bytes((1, 8, mode, 2, strength, 1, pwm, timer, 0, 0))


def sensitivity(part: int, left: int, right: int) -> bytes:
    return _prefix(0, 7) + bytes((4, 3, part, left, right))


@dataclass(frozen=True, slots=True)
class AlarmStatus:
    repeat: int
    wake: int
    hour: int
    minute: int
    enabled: bool
    flag: bool


def alarm_days(value: int) -> int:
    """The repeat days of a reported day byte. Without bit 7 the alarm rings once."""
    return value & 0x7F if value >= 0x80 else 0


def alarm_status(data: bytes) -> AlarmStatus | None:
    if len(data) < 13 or not data.startswith(b"\x2a\x00\x00\x03\x81\x08\x01"):
        return None
    return AlarmStatus(
        alarm_days(data[7]), data[8], data[10], data[11], data[9] == 1, data[12] == 1,
    )


def split_alarm_status(data: bytes) -> tuple[int, AlarmStatus] | None:
    if (
        len(data) < 13 or data[0] != 0x2A or data[1] not in (1, 2)
        or data[2:7] != b"\x00\x03\x81\x08\x01"
    ):
        return None
    return data[1], AlarmStatus(alarm_days(data[7]), data[8], data[10], data[11], data[9] == 1, data[12] == 1)


@dataclass(frozen=True, slots=True)
class MassageStatus:
    mode: int
    intensity: int
    timer_minutes: int


def split_massage_status(data: bytes) -> tuple[MassageStatus, MassageStatus] | None:
    if (
        len(data) < 13 or data[:2] != b"\x2a\x00" or data[3:5] != b"\x02\x81" or data[6] != 3
    ):
        return None

    def decode(offset: int) -> MassageStatus:
        # The app shows the first, second and third ten minutes as 10, 20 and 30 Min.
        seconds = int.from_bytes(data[offset + 1:offset + 3], "little")
        minutes = (seconds // 600 + 1) * 10 if seconds else 0
        return MassageStatus(data[offset] >> 4, data[offset] & 0x0F, minutes)

    return decode(7), decode(10)


@dataclass(frozen=True, slots=True)
class SleepSettings:
    mode: int
    strength: int
    pwm: int
    part: int
    left: int
    right: int


def sleep_settings(data: bytes) -> SleepSettings | None:
    if len(data) < 15 or not data.startswith(b"\x2a\x00\x00\x07\x81\x09"):
        return None
    mode = data[6]
    return SleepSettings(
        mode, data[8] or int(mode != 0), data[9], data[14], data[13] & 15, data[13] >> 4,
    )


@dataclass(frozen=True, slots=True)
class MfpStatus:
    slow: bool | None
    normal_light: bool | None
    feature_ids: tuple[int, ...] | None = None


def mfp_status(data: bytes) -> MfpStatus | None:
    if len(data) < 8 or not data.startswith(b"\x2a\x00\x00\x05\x81\x0e"):
        return None
    normal_light = data[12] == 1 if len(data) > 12 else None
    if data[7] == 1 and len(data) >= 11:
        return MfpStatus(bool(data[10] & 1), normal_light)
    if data[7] == 2 and len(data) >= 9 and (end := 9 + 2 * data[8]) <= len(data):
        ids = tuple(int.from_bytes(data[i:i + 2], "little") for i in range(9, end, 2))
        return MfpStatus(None, normal_light, ids)
    return None
