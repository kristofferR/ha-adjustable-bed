"""Transactions, payloads and reports shared by both Bryte mattress generations."""

from __future__ import annotations

import hashlib
import re
import struct
import zlib
from collections import OrderedDict
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import IntEnum


class Command(IntEnum):
    REPORT_PRESSURE = 10
    SAVE_ZONES = 22
    SIDE_SETTINGS = 23
    RESTART = 25
    READ_SIDE_SETTINGS = 36
    SYSTEM_SETTINGS = 41
    READ_SETTINGS = 42
    START = 44
    STOP = 45
    OPERATIONS = 46
    STOP_SURFACE = 48
    INFORMATION = 50
    RESET_SIDE = 53
    CANCEL_TASK = 55
    FACTORY_RESET = 56
    CHANNEL = 68
    OCCUPANCY = 71
    EQUALIZE = 72
    ACCENTUATE = 73
    CHALLENGE = 74
    AUTHORIZE = 75
    CLOCK = 76


class Side(IntEnum):
    LEFT = 0
    RIGHT = 1
    BOTH = 2


WAVE, TIMELINE, WAKE, QUICK = 19, 37, 38, 39
STARTING, RUNNING, STOPPING, ENDED = 2, 3, 4, 5


@dataclass(frozen=True, slots=True)
class Request:
    command: Command
    data: bytes = b""

    def frames(self, tx: int) -> Iterator[bytes]:
        head = bytes((self.command, tx))
        data = self.data
        if data and (
            len(data) >= 17
            or self.command
            in (
                Command.SIDE_SETTINGS,
                Command.SYSTEM_SETTINGS,
                Command.START,
            )
        ):
            yield head + b"\x02" + len(data).to_bytes(4) + bytes(13)
        end = len(data) // 17 * 17
        for offset in range(0, end, 17):
            yield head + b"\x00" + data[offset : offset + 17]
        yield head + b"\x01\x00" + data[end:].ljust(16, b"\x00")


def channel(nonce: int) -> Request:
    return Request(Command.CHANNEL, nonce.to_bytes(8, signed=True))


def channel_index(data: bytes, nonce: int) -> int:
    if len(data) < 9 or data[:8] != channel(nonce).data or data[8] > 9:
        raise ValueError
    return data[8]


def _string(value: str) -> bytes:
    data = value.encode()
    return len(data).to_bytes(4) + data


def challenge(app: str) -> Request:
    return Request(Command.CHALLENGE, _string(app))


def parse_challenge(data: bytes) -> tuple[str, str, str, int]:
    fields = []
    for _ in range(3):
        size = int.from_bytes(data[:4])
        if len(data) < size + 4:
            raise ValueError
        fields.append(data[4 : 4 + size].decode())
        data = data[4 + size :]
    if len(data) != 1 or not fields[2]:
        raise ValueError
    return fields[0], fields[1], fields[2], data[0]


def authorize(app: str, bed: str, serial: str, license_input: str, mode: int) -> Request:
    if not license_input or mode not in (1, 2, 3):
        raise ValueError
    if mode == 1:
        text = app + bed + serial + license_input
    elif mode == 2:
        text = serial + app + bed + license_input
    else:
        text = license_input + serial + app + bed
    return Request(Command.AUTHORIZE, _string(hashlib.sha512(text.encode()).hexdigest()))


def read_settings(*ids: int) -> Request:
    return Request(Command.READ_SETTINGS, bytes((len(ids), *ids)))


def information(*ids: int) -> Request:
    return Request(Command.INFORMATION, bytes((len(ids), *ids)))


def clock(seconds: int) -> Request:
    return Request(Command.CLOCK, seconds.to_bytes(4))


def zones(side: Side, values: Sequence[int], *, preview: bool = False) -> Request:
    if len(values) != 8:
        raise ValueError
    return Request(Command.SAVE_ZONES, bytes((side, 1, *values, preview)))


def _float32(value: float) -> float:
    return struct.unpack(">f", struct.pack(">f", value))[0]


def adaptive(side: Side, target: int, level: float | None = None) -> Request:
    if level is None:
        return Request(Command.EQUALIZE, bytes((side, 1, target, 0)))
    return Request(
        Command.ACCENTUATE, bytes((side, 1, target, int(_float32(_float32(level) * 10)), 0))
    )


def quick(side: Side, values: Sequence[int], code: str, *, restore: bool) -> Request:
    name = code.encode()
    if len(values) != 8 or len(name) > 245:
        raise ValueError
    return Request(
        Command.START,
        struct.pack(">BBHBB", side, QUICK, 150 if restore else 120, 10 + len(name), len(name))
        + name
        + bytes((restore, *values)),
    )


def _gzip(data: bytes) -> bytes:
    # One RFC 1952 member with a deterministic header, as in the frozen fixtures.
    encoder = zlib.compressobj(wbits=-15)
    return (
        bytes.fromhex("1f8b0800000000000000")
        + encoder.compress(data)
        + encoder.flush()
        + struct.pack("<II", zlib.crc32(data), len(data))
    )


def timeline(
    side: Side, duration: int, eid: str, device: str, content: str | None, *, compress: bool
) -> Request:
    # The app allocates by Java string length but writes UTF-8 for both IDs.
    a, b = eid.encode("ascii"), device.encode("ascii")
    blob = b""
    if content is not None:
        blob = re.sub(r"\s", "", content).encode()
        if compress:
            blob = _gzip(blob)
    extra = (
        len(a).to_bytes(2)
        + a
        + bytes([len(b)])
        + b
        + len(blob).to_bytes(4)
        + blob
        + (b"\x01" if compress else b"")
    )
    return Request(
        Command.START, struct.pack(">BBHB", side, TIMELINE, duration, min(255, len(extra))) + extra
    )


def run(side: Side, code: int, seconds: int, extra: bytes = b"") -> Request:
    return Request(Command.START, struct.pack(">BBHB", side, code, seconds, len(extra)) + extra)


def stop(identifier: int, code: int, *, cancel: bool = False) -> Request:
    return Request(Command.STOP, bytes((identifier, code, cancel)))


def cancel_wake(side: Side) -> Request:
    """Skip today's wake program, the only task the app cancels by number."""
    return Request(Command.CANCEL_TASK, bytes((side, 1)))


def surface_stop(side: Side) -> Request:
    return Request(
        Command.STOP_SURFACE,
        bytes(
            (
                side in (Side.LEFT, Side.BOTH),
                side in (Side.RIGHT, Side.BOTH),
                side == Side.BOTH,
                1,
                0,
                0,
            )
        ),
    )


REFRESH = Request(Command.OPERATIONS, bytes((1, 1, 1)))
RESTART = Request(Command.RESTART)
DELAYED_RESTART = Request(Command.RESTART, b"\x03")
RESET = Request(Command.FACTORY_RESET)


def reset_side(side: Side) -> Request:
    return Request(Command.RESET_SIDE, bytes((side,)))


def reporting(enabled: bool) -> Request:
    return Request(Command.REPORT_PRESSURE, bytes((Side.BOTH, 2, 1 if enabled else 2)))


def occupancy(side: Side, occupied: bool) -> Request:
    return Request(Command.OCCUPANCY, bytes((side, occupied)))


def setting(key: int, value: bytes | str | bool | int) -> bytes:
    if isinstance(value, str):
        data = value.encode()
    elif isinstance(value, bool):
        data = bytes([1 if value else 2])
    elif isinstance(value, int):
        data = bytes([value])
    else:
        data = value
    return bytes((key, len(data))) + data


def wake_offset(seconds: int) -> bytes:
    return setting(26, seconds.to_bytes(2, signed=True))


def side_settings(side: Side, settings: Iterable[bytes]) -> Request:
    return Request(Command.SIDE_SETTINGS, b"".join(bytes([side]) + row for row in settings))


def read_side_settings(side: Side, *ids: int) -> Request:
    return Request(Command.READ_SIDE_SETTINGS, bytes((side, len(ids), *ids)))


def day_times(rows: Iterable[tuple[int, int]]) -> bytes:
    """Encode (day, minutes after midnight) rows as one setting's value."""
    return b"".join(struct.pack(">BH", day, minutes) for day, minutes in rows)


def schedule(days: Sequence[tuple[int, int, int]]) -> Iterator[bytes]:
    seen = {day for day, _, _ in days}
    missing = [(day, 65535, 65535) for day in range(1, 8) if day not in seen]
    for day, wake, bed in (*days, *missing):
        yield setting(3, struct.pack(">BH", day, wake))
        yield setting(4, struct.pack(">BH", day, bed))


@dataclass(frozen=True, slots=True)
class Reply:
    opcode: int
    tx: int
    status: int | None
    data: bytes


class Receiver:
    """Use separate response and broadcast assemblers. The first fragment owns status.

    ``paired`` names the reports whose length counts two-byte pairs, not bytes.
    """

    def __init__(self, paired: Collection[int] = ()) -> None:
        self._paired = frozenset(paired)
        self._parts: OrderedDict[int, tuple[int, int, bytearray]] = OrderedDict()

    def feed(self, frame: bytes) -> Reply | None:
        if not 4 <= len(frame) <= 20:
            raise ValueError
        op, tx, flag = frame[:3]
        last = flag & 15 == 1
        if flag & 15 == 2:
            self._parts.pop(tx, None)
            length = int.from_bytes(frame[3:7]) * (2 if op in self._paired else 1)
            if len(frame) < 7 or length > 65536:
                raise ValueError
            if len(self._parts) == 200:
                self._parts.popitem(last=False)
            self._parts[tx] = op, length, bytearray()
            return None
        group = self._parts.pop(tx, None)
        if group is None:
            if not last:
                raise ValueError
            return Reply(op, tx, frame[3], frame[4:])
        first, length, buf = group
        buf.extend(frame[4:] if last else frame[3:])
        if op != first or len(buf) > length + 16:
            raise ValueError
        if not last:
            self._parts[tx] = group
            return None
        if len(buf) < length:
            raise ValueError
        return Reply(op, tx, None, bytes(buf[:length]))


def fields(data: bytes) -> dict[int, bytes]:
    result: dict[int, bytes] = {}
    while data:
        if len(data) < 2 or len(data) < 2 + data[1]:
            raise ValueError
        key, length = data[:2]
        result.setdefault(key, data[2 : 2 + length])
        data = data[2 + length :]
    return result


def side_fields(data: bytes) -> list[tuple[Side, int, bytes]]:
    result = []
    while data:
        if len(data) < 3 or len(data) < 3 + data[2]:
            raise ValueError
        side, key, length = data[:3]
        result.append((Side(min(side, 2)), key, data[3 : 3 + length]))
        data = data[3 + length :]
    return result


def pairs(data: bytes) -> list[tuple[int, int]]:
    return list(zip(data[::2], data[1::2], strict=True))


def reachability(data: bytes) -> bool:
    value = fields(data).get(1)
    if value == b"":
        raise ValueError
    return value is not None and value[0] == 1


@dataclass(frozen=True, slots=True)
class Adjustment:
    start: int | None
    estimate: int
    end: int | None
    saved: bool
    targets: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Operation:
    identifier: int
    code: int
    state: int
    side: Side
    duration: int
    remaining: int
    content: str | None = None
    device: str | None = None
    adjustment: Adjustment | None = None
    extra: bytes = b""

    @property
    def key(self) -> tuple[int, int]:
        return self.identifier, self.code


def operations(data: bytes) -> list[Operation]:
    result: list[Operation] = []
    while data:
        if len(data) < 9 or len(data) < 9 + data[8]:
            raise ValueError
        identifier, code, state, side, duration, remaining, n = struct.unpack_from(">BBBBHHB", data)
        extra, data = data[9 : 9 + n], data[9 + n :]
        content = device = adjustment = None
        if code == TIMELINE:
            # This reader adds the two length bytes. The sender writes BE16.
            size = sum(extra[:2])
            if n < 3 + size or n < 3 + size + extra[2 + size]:
                raise ValueError
            content = extra[2 : 2 + size].decode("latin1") or None
            device = extra[3 + size : 3 + size + extra[2 + size]].decode("latin1") or None
        elif code == QUICK:
            if n < 21:
                raise ValueError
            start, estimate, end, saved, *values = struct.unpack_from(">iiiB8B", extra)
            adjustment = Adjustment(
                start if start > 0 else None,
                estimate,
                end if end > 0 else None,
                saved == 1,
                tuple(values),
            )
        result.append(
            Operation(
                identifier,
                code,
                state,
                Side(min(side, 2)),
                duration,
                remaining,
                content,
                device,
                adjustment,
                extra,
            )
        )
    return result


def sensor_values(data: bytes) -> list[tuple[int, int]]:
    result = []
    remaining = len(data)
    while remaining > 0:
        if len(data) < 2 or len(result) == 40:
            raise ValueError
        key, size = data[:2]
        # The app charges the declared size but consumes at most two value bytes.
        width = min(size, 2)
        if len(data) < 2 + width:
            raise ValueError
        result.append((key, int.from_bytes(data[2 : 2 + width])))
        data = data[2 + width :]
        remaining -= 2 + size
    return result


def climate(data: bytes) -> tuple[int, str | None, float, str | None, float]:
    if len(data) < 8:
        raise ValueError
    system, left, ltemp, right, rtemp = struct.unpack_from(">xb bH bH", data)
    modes = {1: "auto", 2: "heat", 3: "cool", 4: "off"}
    return system, modes.get(left), _float32(ltemp / 100), modes.get(right), _float32(rtemp / 100)


def pressure(data: bytes) -> tuple[float, ...]:
    if len(data) < 18:
        raise ValueError
    return tuple(v / 1000 for v in struct.unpack_from(">8H", data, 2))


def surface(value: int) -> str:
    return {0: "occupied", 2: "moving"}.get(value, "empty")
