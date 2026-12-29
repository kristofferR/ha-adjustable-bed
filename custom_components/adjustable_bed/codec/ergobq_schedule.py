"""Decode the ErgoBQ DP41 raw schedule model."""

from dataclasses import dataclass
from typing import Final

from .ergobq import NO_MASSAGE, Light, Massage, diy_length

_HEADER: Final = 6
_CUSTOM_LENGTH: Final = 24
_APP_LIGHT_DEFAULT: Final = Light(brightness=100, red=255, green=255, blue=255)


@dataclass(frozen=True, slots=True)
class CustomActions:
    position: bool = False
    scene: int = 255
    massage: bool = False
    sync: bool = False
    head: Massage = NO_MASSAGE
    legs: Massage = NO_MASSAGE
    light: Light = _APP_LIGHT_DEFAULT


@dataclass(frozen=True, slots=True)
class CustomActionBytes:
    """The 1.9 feedback record establishes boundaries and missing defaults."""

    flags: bytes = b"\x00\xff\x00\x00"
    head: bytes = bytes(4)
    legs: bytes = bytes(4)
    light: bytes = _APP_LIGHT_DEFAULT.encode()


@dataclass(frozen=True, slots=True)
class DiyAction:
    mode: int
    program: bytes | None


@dataclass(frozen=True, slots=True)
class Schedule:
    task: int
    enabled: bool
    repeat: int
    hour: int
    minute: int
    actions: CustomActions | CustomActionBytes | DiyAction


@dataclass(frozen=True, slots=True)
class ScheduleReport:
    schedules: tuple[Schedule, ...] = ()
    deleted_task: int | None = None
    clear_all: bool = False


def _custom(record: bytes, *, current: bool) -> Schedule:
    if len(record) < 10:
        return Schedule(1, False, 0, 0, 0, CustomActionBytes() if current else CustomActions())
    task, status, repeat, hour, minute = record[:5]
    if current:
        return Schedule(
            task, status == 2, repeat, hour, minute,
            CustomActionBytes(
                record[6:10],
                record[10:14] if len(record) >= 14 else bytes(4),
                record[14:18] if len(record) >= 18 else bytes(4),
                record[18:24] if len(record) >= _CUSTOM_LENGTH else _APP_LIGHT_DEFAULT.encode(),
            ),
        )
    position, scene, massage, sync = record[6:10]

    def zone(offset: int) -> Massage:
        if len(record) < offset + 4:
            return NO_MASSAGE
        on, intensity, mode, minutes = record[offset : offset + 4]
        return Massage(on == 1, intensity, mode if mode < 4 else 0, minutes)

    light = _APP_LIGHT_DEFAULT
    if len(record) >= _CUSTOM_LENGTH:
        on, brightness, red, green, blue, minutes = record[18:24]
        light = Light(on == 1, brightness, red, green, blue, minutes)
    return Schedule(
        task,
        status == 2,
        repeat,
        hour,
        minute,
        CustomActions(
            position == 1,
            scene if scene in range(8) else 255,
            massage == 1,
            sync == 1,
            zone(10),
            zone(14),
            light,
        ),
    )


def _candidate(data: bytes, pos: int) -> bool:
    task, status, repeat, hour, minute, family = data[pos : pos + _HEADER]
    return (
        1 <= task <= 5
        and status in (1, 2)
        and not repeat & 1
        and hour < 24
        and minute < 60
        and (
            family == 0
            and len(data) - pos >= _CUSTOM_LENGTH
            or family == 1
            and len(data) - pos > _HEADER
        )
    )


def parse_schedule(data: bytes | int, *, current: bool = False) -> ScheduleReport:
    """Use the app's compact, structured, then scanned DIY boundary priority."""
    if isinstance(data, int):
        return ScheduleReport(deleted_task=data)
    size = len(data)
    ends = [0] * size
    modes: set[int] = set()
    complete = [False] * size + [True]
    next_candidate = [size] * (size + 1)
    # Suffix checks may themselves contain DIY items. Compute them right to
    # left so each decision can reuse the results without recursive scans.
    for pos in range(size - _HEADER, -1, -1):
        body = pos + _HEADER
        status, family = data[pos + 1], data[pos + 5]
        end = 0
        if status == 0:
            end = body
        elif family == 0:
            end = min(size, pos + _CUSTOM_LENGTH)
        elif family == 1 and body < size:
            if 11 <= data[body] <= 30 and complete[body + 1]:
                end = body + 1
                modes.add(pos)
            elif (length := diy_length(data[body:])) is not None:
                end = body + length
            else:
                end = next_candidate[body + 1]
                if current and end == size:
                    end = body + 1
                    modes.add(pos)
        ends[pos] = end
        complete[pos] = end > 0 and complete[end]
        next_candidate[pos] = (
            pos if complete[pos] and _candidate(data, pos) else next_candidate[pos + 1]
        )

    schedules = []
    pos = 0
    while pos < size and (end := ends[pos]):
        task, status, repeat, hour, minute, family = data[pos : pos + _HEADER]
        if status == 0:
            # A reachable delete replaces any prefix, even if it is clear-all.
            return ScheduleReport(deleted_task=task, clear_all=task == 255)
        if family == 0:
            schedules.append(_custom(data[pos:end], current=current))
        else:
            body = data[pos + _HEADER : end]
            compact = pos in modes if current else len(body) == 1 and 11 <= body[0] <= 30
            schedules.append(
                Schedule(
                    task,
                    status == 2,
                    repeat,
                    hour,
                    minute,
                    DiyAction(body[0], None if compact else body),
                )
            )
        pos = end
    return ScheduleReport(tuple(schedules))
