"""Diamond mattress channels and responses. Three envelopes are shared with Adapt."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from . import aireloom_adapt as shared

PROFILE = "0f62279c-cc98-4071-bb8d-1039741ce4c4"
PRESSURE = "b323ab4e-b8fd-4cea-a382-4b0d51b218c8"
BCG = "c84c3f2f-9d46-4294-9c5b-182044de97a9"
CALIBRATION = "194a8742-e757-480c-958a-7f749fd22946"
SERIAL = shared.SERIAL
CLOCK = shared.CLOCK
STATUS = shared.STATUS
LEGACY = shared.PROFILE
BLE = shared.FIRMWARE
PIC = shared.SOFTWARE
SERVICES = {
    **{key: shared.SERVICES[key] for key in (CLOCK, BLE, PIC, LEGACY, STATUS, SERIAL)},
    PROFILE: shared.MATTRESS,
    PRESSURE: shared.MATTRESS,
    BCG: shared.MATTRESS,
    CALIBRATION: "3dfafd40-90ef-11e4-b4ef-0002a5d5c51b",
}
PRIVATE = frozenset(SERVICES) - {BLE, PIC}
LEFT, RIGHT, BOTH = 0, 1, 2
SIDES = ("left", "right", "both")
ACCELEROMETERS = shared.serial(8, bytes(5) + b"\x01" + bytes(4) + b"\x02")
MASSAGE_OFF = shared.serial(0xA5, bytes([1, 0, 0, 0, 0, 0, BOTH]))


def clock(seconds: int, offset_seconds: float) -> bytes:
    return shared.clock(math.floor(offset_seconds / 3600 + 0.5) % 256, seconds)


def metrics(weight: float, height: float) -> bytes:
    return struct.pack("<HH", math.floor(weight * 10 + 0.5), math.floor(height * 10 + 0.5))


def paired(mode: int, left: bytes, right: bytes) -> bytes:
    return bytes([0, mode]) + left + right


def individual(mode: int, side: int, person: bytes, age: int, female: bool) -> bytes:
    return bytes([5, 0, mode, side]) + person + bytes([age, int(not female), 3])


def chambers(mode: int, levels: list[int]) -> bytes:
    mapping = (0, 5, 10, 30, 60, 100, 127)
    # The shared builder packs signed words. Preserve all 16 bits of direct values.
    values = tuple(mapping[x] if 0 <= x <= 6 else x if x < 32768 else x - 65536 for x in levels)
    return shared.profile(mode, values + (0,) * (12 - len(values)))


def pressures(side: int, seconds: int, period_ms: int = 1000) -> bytes:
    return struct.pack("<BBII", int(seconds > 0), side, seconds, period_ms)


STOP_PRESSURES = pressures(BOTH, 0)


def store(side: int, selector: int) -> bytes:
    return bytes([0, 1, 0, side, 255, 1, 0, selector]) + b"\xff" * 4 + bytes(55)


def firmness(side: int, kind: int, tail: bytes, delay: int = 0) -> bytes:
    return shared.serial(0xA5, struct.pack("<BBIBBI", 1, 8, 0, side, kind, delay) + tail)


def fine(side: int, shoulder: int, lumbar: int) -> bytes:
    return firmness(side, 6, struct.pack("<bxbxB", shoulder, lumbar, 1))


def heater(minutes: int, level: int) -> bytes:
    # The duration overwrites the earlier side field, even on stop.
    return shared.serial(
        0xA5, struct.pack("<BBBBI12x", 1, 6, bool(minutes), level + 1, minutes * 60000 or 1000)
    )


def vibration(side: int, minutes: int, program: int, level: int) -> bytes:
    return shared.serial(
        0xA5,
        struct.pack(
            "<BBIBBB11x", 0, 4, minutes * 60000 or 1000, side, program + 1, level if minutes else 0
        ),
    )


def massage(side: int, minutes: int, program: int) -> bytes:
    if not minutes:
        return MASSAGE_OFF
    return shared.serial(0xA5, struct.pack("<BBIBB12x", 1, 4, minutes * 60000, side, program))


def revision(data: bytes) -> tuple[str, str]:
    if not data or not (1 < data[0] < 63 or len(data) > 1 and data[1] >= 49):
        return ".".join(map(str, data)), "-"
    if len(data) == 1:
        return f"{data[0] >> 4}.{data[0] & 15}.", "-"
    pic = f"{data[0] >> 4}.{data[0] & 15}.{data[1]}"
    if len(data) == 2:
        return pic, "-"
    x = data[2]
    valve = f"{x >> 2}.{x & 3}" if x & 3 else str(x)
    return pic, valve + ",".join(map(str, data[3:]))


@dataclass(frozen=True, slots=True)
class Pressure:
    side: int
    temperature: float
    valves: tuple[int, ...]
    absolute_temperature: float
    absolute_pressure: float


def pressure(data: bytes) -> Pressure | None:
    if len(data) not in (15, 20):
        return None
    side, temp, *values, absolute, ambient = struct.unpack_from(
        "<BH4HHH" if len(data) == 15 else "<BH4BHH", data
    )
    return Pressure(min(side, BOTH), temp / 100, tuple(values), absolute / 100, ambient / 100)


@dataclass(frozen=True, slots=True)
class Status:
    pressures: tuple[int, ...]
    angles: tuple[float, float] | None
    movement: tuple[float, float] | None
    last_movement: tuple[int, int]
    presence: tuple[bool, bool]
    sessions: tuple[bool, bool]
    moving: tuple[bool, bool]


def status(data: bytes, angles: bool) -> Status | None:
    if len(data) < 20:
        return None
    movement = tilt = None
    if angles:
        ml, al, mr, ar = struct.unpack_from("<4f", data)
        if not all(map(math.isfinite, (ml, al, mr, ar))):
            return None
        movement, tilt = (ml, mr), (al, ar)
    left, right, flags = struct.unpack_from("<bbB", data, 16)
    if not any(data[12:16]):
        right = 0
        flags &= ~0x22  # The right recording bit survives.
    return Status(
        () if angles else tuple(data[:12]),
        tilt,
        movement,
        (2 * left, 2 * right),
        (bool(flags & 1), bool(flags & 2)),
        (bool(flags & 4), bool(flags & 8)),
        (bool(flags & 16), bool(flags & 32)),
    )


@dataclass(frozen=True, slots=True)
class Reading:
    side: int
    timestamp: int
    heart_rate: int
    respiratory_rate: int
    systolic_volume: int
    heart_rate_variability: int
    signal_strength: int
    signal_status: int
    beat_interval: int
    previous_interval: int
    earlier_interval: int


def bcg(data: bytes) -> Reading | None:
    if len(data) < 41 or data[0] > RIGHT:
        return None
    sample = Reading(*struct.unpack_from("<B10I", data))
    return sample if sample.signal_status != 2 else None


def legacy_progress(data: bytes, previous: int) -> int | None:
    if len(data) < 2:
        return None
    tag = data[1]
    if tag == 1:
        return 100
    if 0xF1 <= tag <= 0xF7 or 0xE1 <= tag <= 0xE4:
        return -1
    if tag != 0xE5:
        return None
    steps = [x >> 4 for x in data[4:16] if x >> 4]
    if not steps:
        return min(98, previous + 10)
    full = 100 // len(steps)
    half = full // 2
    progress = 5 + half * steps.count(2) + full * steps.count(3)
    return min(98, progress if progress > previous else previous + half // 4)


def calibration_reply(data: bytes) -> bool:
    return len(data) >= 6 and data[1] in (1, 2)


def serial_data(data: bytes, opcode: int) -> bytes | None:
    if len(data) < 5 or not data[0] or not data[1] or data[4] != opcode:
        return None
    size = data[1] - 1
    return data[5 : 5 + size].ljust(size, b"\0")


@dataclass(frozen=True, slots=True)
class Event:
    side: int
    complete: bool
    step: int | None = None
    progress: float | None = None


def event(body: bytes, mode: int, kind: int) -> Event:
    code = body[1] if len(body) > 1 else None
    side = body[2] if len(body) > 2 and body[2] < BOTH else BOTH
    step = body[3] if len(body) > 3 else None
    if body[:1] == b"\0":
        return Event(side, True, progress=1 if code in (0, 242) or step == 5 else None)
    if code == 0:
        return Event(side, mode != 8, progress=int(mode != 8))
    if code != 5:
        return Event(side, True)
    if step is None:
        return Event(side, False)
    count = {4: 5, 6: 5, 7: 5, 5: 2, 2: 10}.get(kind, 6)
    return Event(side, step >= count, step - 1, min(step / count, 1))
