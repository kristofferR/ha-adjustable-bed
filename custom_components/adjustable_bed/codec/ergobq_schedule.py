"""Decode the ErgoBQ DP41 raw schedule model."""

from dataclasses import dataclass
from typing import Final

from .ergobq import (
    NO_MASSAGE,
    Light,
    Massage,
    custom_schedule,
    diy_length,
    integer,
    schedule_header,
)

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
class DiyAction:
    mode: int
    program: bytes | None


@dataclass(frozen=True, slots=True)
class DiyMetadata:
    mode: int | None
    mode_type: int | None
    program_hex: str | None

    def catalog_match(self, catalog: tuple[DiyMetadata, ...]) -> DiyMetadata | None:
        if self.mode is not None:
            match = next((entry for entry in catalog if entry.mode == self.mode), None)
            if match is not None:
                return match
        if normalized := (self.program_hex or "").strip().lower():
            return next(
                (entry for entry in catalog
                 if (entry.program_hex or "").strip().lower() == normalized),
                None,
            )
        return None

    def with_catalog(
        self, catalog: tuple[DiyMetadata, ...], *, refresh: bool = False
    ) -> DiyMetadata:
        if (match := self.catalog_match(catalog)) is None:
            return self
        if refresh:
            return DiyMetadata(
                self.mode, match.mode_type, (match.program_hex or "").strip() or self.program_hex,
            )
        return DiyMetadata(
            self.mode,
            self.mode_type if match.mode_type is None else match.mode_type,
            self.program_hex if match.program_hex is None else match.program_hex,
        )

    def encode(self, task: int, status: int, repeat: int, hour: int, minute: int) -> bytes:
        header = schedule_header(task, status, repeat, hour, minute)
        program_hex = (self.program_hex or "").strip()
        if self.mode_type != 1 and program_hex and (status == 0 or self.mode_type is not None):
            # The editor forwards its selected bytes, including full programs
            # recovered from a malformed schedule suffix.
            digits = "".join(program_hex.split())
            program = bytes.fromhex(digits[:len(digits) - len(digits) % 2])
            if program:
                return header + b"\x01" + program
            raise ValueError("DIY program is empty")
        if (status == 0 and self.mode is not None) or (status != 0 and self.mode_type == 1):
            if self.mode is None:
                raise ValueError("A saved DIY program needs a mode")
            return header + bytes((1, integer(self.mode, 11, 30)))
        if status == 0:
            return custom_schedule(
                task, status, repeat, hour, minute, scene=255, light=_APP_LIGHT_DEFAULT, current=True,
            )
        raise ValueError("DIY schedule requires a saved mode or a typed program")


@dataclass(frozen=True, slots=True)
class Schedule:
    task: int
    enabled: bool
    repeat: int
    hour: int
    minute: int
    actions: CustomActions | DiyAction


@dataclass(frozen=True, slots=True)
class ScheduleReport:
    schedules: tuple[Schedule, ...] = ()
    deleted_task: int | None = None
    clear_all: bool = False


def _custom(record: bytes) -> Schedule:
    if len(record) < 10:
        return Schedule(1, False, 0, 0, 0, CustomActions())
    task, status, repeat, hour, minute = record[:5]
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
            schedules.append(_custom(data[pos:end]))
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
