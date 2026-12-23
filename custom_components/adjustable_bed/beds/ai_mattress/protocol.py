"""Record builders for AI MATTRESS. Fields are zero-based after the opcode."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from math import floor, isfinite

from ...codec.stareep_mi import app_frame, standard_trailer
from ...errors import invalid
from ...profiles.sensai import SIDES, Side
from ..sensai.protocol import ZONE_ORDER


def message(*records: bytes) -> bytes:
    return standard_trailer(app_frame(*records))


def partial(op: int, size: int, offset: int, value: int) -> bytes:
    data = bytearray(b"\xff" * size)
    data[offset] = value
    return bytes((op,)) + data


def motor(side: Side, axis: str, level: int, count: int) -> bytes:
    slot = 2 * SIDES.index(side) + int(axis == "foot")
    return partial(0x18, 4, 1 if slot == 3 and count == 3 else slot, level)


def pressure(op: int, count: int, levels: dict[int, int], *, saved: bool = False) -> bytes:
    slots = {}
    for index, level in levels.items():
        side, zone = divmod(index, count)
        slots[side * count + (ZONE_ORDER[zone] if count == 6 else zone)] = level
    if op == 0x8B and not saved:
        mask = sum(1 << i for i in slots)
        return (
            b"\x8b"
            + b"\xff" * 40
            + mask.to_bytes(4, "big")
            + next(iter(slots.values())).to_bytes(2, "big")
        )
    words = 12 if op == 0x62 else 20
    return (
        bytes((op,))
        + b"".join(slots.get(i, 65535).to_bytes(2, "big") for i in range(words))
        + (b"\x00" * 4 + b"\xff\xff" if op == 0x8B else b"")
    )


def manual_heat(tile: int, temperature: int | None = None, minutes: int | None = None) -> bytes:
    seconds = 65535 if minutes is None else minutes * 60
    return (
        bytes((0x66, tile))
        + b"\xff" * 7
        + bytes((temperature or 255,))
        + seconds.to_bytes(2, "big")
    )


def schedule(
    tile: int, enabled: bool, start: time, end: time, days: int, preset: int, current: int
) -> bytes:
    return bytes(
        (
            0x66,
            tile,
            enabled,
            start.hour,
            start.minute,
            end.hour,
            end.minute,
            days,
            preset,
            current,
            255,
            255,
        )
    )


def reservation(now: datetime, start: time, enabled: bool, short: bool) -> bytes:
    day = now.date() + timedelta(days=int(start <= now.time()))
    return bytes(
        (
            0xEC,
            enabled,
            start.hour,
            start.minute,
            day.year % 100,
            day.month,
            day.day,
            2 if short else 4,
        )
    )


def curve(slot: int, points: list[float]) -> bytes:
    if not 1 <= slot <= 3 or not 1 <= len(points) <= 36:
        raise invalid("option_unavailable")
    values = bytearray((slot - 1, len(points)))
    for point in points:
        scaled = point * 10
        if not isfinite(scaled) or not 0 <= (value := floor(scaled + 0.5)) <= 65535:
            raise invalid("option_unavailable")
        values.extend(value.to_bytes(2, "big"))
    return bytes(values)


def plan(
    start: time,
    end: time,
    days: int,
    enabled: bool,
    ai: bool,
    temperatures: list[int],
    durations: list[int],
) -> bytes:
    if ai:
        span = ((end.hour - start.hour) * 60 + end.minute - start.minute) % 1440 or 1440
        durations = [span // 180] * 3
        if temperatures[0] not in (28, 24, 19) or temperatures[2] not in (19, 24, 28):
            raise invalid("option_unavailable")
    pairs = [v for pair in zip(durations, temperatures, strict=True) for v in pair]
    return bytes((start.hour, start.minute, end.hour, end.minute, *pairs, 1, days, enabled, ai))


def plan_record(index: int, plans: list[bytes | None]) -> bytes:
    # A hidden slot can still have local metadata. On the pad it is absent.
    return bytes((0xF2 + index,)) + b"".join(
        row if row and row[10] == 1 else b"\xff" * 14 for row in plans
    )


def describe(data: bytes) -> str:
    return f"{data[0]:02}:{data[1]:02} – {data[2]:02}:{data[3]:02}"


def countdown(data: bytes) -> str | None:
    seconds = int.from_bytes(data, "big")
    return f"{seconds // 60}:{seconds % 60:02}" if seconds not in (0, 65535) else None
