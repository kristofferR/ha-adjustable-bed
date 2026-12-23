"""Aireloom Adapt and iBedFLEX mattresses. Separate serial, profile, clock and session channels."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

NAME = "00002a00-0000-1000-8000-00805f9b34fb"
HARDWARE = "00002a27-0000-1000-8000-00805f9b34fb"
FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
SOFTWARE = "00002a28-0000-1000-8000-00805f9b34fb"
SERIAL = "aa40ed00-65c2-11e4-9de0-0002a5d5c51b"
DATE = "def0d9a0-90ee-11e4-8e4a-0002a5d5c51b"
CLOCK = "0ccd9540-86c0-11e4-9f08-0002a5d5c51b"
PROFILE = "96dcd8c0-5a8a-11e4-b07a-0002a5d5c51b"
STATUS = "83e26b60-5a8d-11e4-8a2e-0002a5d5c51b"
HISTORY = "b6bab720-5f80-11e4-94d6-0002a5d5c51b"
INFO_SERVICE = "0000180a-0000-1000-8000-00805f9b34fb"
MATTRESS = "f2348740-5a80-11e4-86f7-0002a5d5c51b"
SERVICES: Final = {
    NAME: "00001800-0000-1000-8000-00805f9b34fb",
    HARDWARE: INFO_SERVICE,
    FIRMWARE: INFO_SERVICE,
    SOFTWARE: INFO_SERVICE,
    SERIAL: "866f7780-5a90-11e4-bb37-0002a5d5c51b",
    DATE: "3dfafd40-90ef-11e4-b4ef-0002a5d5c51b",
    CLOCK: "f3740520-86bf-11e4-a036-0002a5d5c51b",
    PROFILE: MATTRESS,
    STATUS: MATTRESS,
    HISTORY: MATTRESS,
}
PRIVATE = frozenset({SERIAL, DATE, CLOCK, PROFILE, STATUS, HISTORY})
DOWNLOAD = b"\xff\x00"


def serial(op: int, data: bytes = b"") -> bytes:
    body = bytes([op]) + data
    return bytes([255, len(body)]) + sum(body).to_bytes(2, "little") + body


CHECK_CODE, SET_CODE, RESET_CODE, LEAK_TEST = 0x10, 0x0E, 0x11, 0x15
CONFIG = serial(7)
ERASE = serial(2)
STOPS = {"both": serial(1), "left": serial(1, b"\0"), "right": serial(1, b"\1")}


def calibration(side: str, weight: float, height: float) -> bytes:
    def narrow(value: float) -> int:
        low = int(min(value, 2147483647)) & 255
        return 0 if low == 255 else low

    return serial(4, bytes([{"left": 1, "right": 2}[side], narrow(weight), narrow(height)]))


def clock(mode: int, epoch: int) -> bytes:
    data = (epoch & 0xFFFFFFFF).to_bytes(4, "little")
    return bytes([15, mode, sum(data) & 255]) + data


def profile(mode: int, values: tuple[int, ...]) -> bytes:
    if len(values) != 12:
        raise ValueError
    body = b"".join(value.to_bytes(2, "big", signed=True) for value in values)
    return bytes([15, mode]) + sum(body).to_bytes(2, "little") + body


def _signed(x: int) -> int:
    return x if x < 128 else x - 256


def dotted(data: bytes) -> str:
    return ".".join(str(_signed(x)) for x in data)


def revision(data: bytes) -> tuple[str, str]:
    if not data or (_signed(data[0]) > 1 and len(data) < 2):
        return "", "-"
    if _signed(data[0]) <= 1 or _signed(data[1]) < 49:
        return dotted(data), "-"
    return f"{data[0] >> 4}.{data[0] & 15}.{data[1]}", ",".join(
        map(str, map(_signed, data[2:]))
    ) or "-"


def _le(data: bytes) -> int:
    return int.from_bytes(data, "little")


def clock_reply(data: bytes) -> tuple[bool, int | None]:
    if data in (b"", b"\xff"):
        raise ValueError
    return not data.startswith(b"\xff\xf1"), _le(data[3:7]) if len(data) >= 3 else None


def user_code(op: int, code: str) -> bytes:
    """Check or set the iBedFLEX user code, one byte per digit."""
    return serial(op, bytes(int(digit) for digit in code))


def reply_data(op: int, data: bytes) -> bytes | None:
    """A reply's payload, empty when the mattress rejected the frame. None is not our reply."""
    if data.startswith(b"\0"):
        return None
    if len(data) < 5 or not data[1] or len(data) < 4 + data[1]:
        raise ValueError
    if data[0] in (241, 242):
        return b""
    # Never count a different operation's delayed reply as an acknowledgement.
    if data[0] != 255 or data[4] != op:
        return None
    if data[1] == 1:
        raise ValueError
    return data[5 : 4 + data[1]]


def serial_reply(op: int, data: bytes) -> dict[str, object] | None:
    if not data.startswith(b"\0") and len(data) > 1 and data[1] > 12:
        raise ValueError
    payload = reply_data(op, data)
    if payload is None:
        return None
    if not payload:
        return {"result": "failed"}
    code = payload[0]
    if op == 7:
        if len(payload) < 9 or code > 1:
            raise ValueError
        return {
            "result": ("saved", "loaded")[code],
            "left_calibration": _signed(payload[1]),
            "right_calibration": _signed(payload[2]),
            "model": {0: "FLEX", 2: "FLEX_AIRELOOM"}.get(payload[3], "DERUCCI"),
            "settings": list(payload[4:9]),
        }
    if op == 1:
        return {
            "result": {0: "idle", 1: "stopped", 2: "stopped", 3: "stopped", 255: "wrong_mode"}.get(
                code, "unknown"
            )
        }
    if op == 2:
        return {"result": "erased" if code else "erase_failed"}
    return {"result": "calibrated" if code == 1 else "calibration_failed"}


@dataclass(frozen=True, slots=True)
class Value:
    value: int
    unit: str


def direct(data: bytes) -> tuple[Value, ...]:
    return tuple(
        Value(x, "mb") if x < 128 else Value(x & 63 if x < 192 else x - 256, "s") for x in data
    )


def stored_profile(data: bytes) -> tuple[Value, ...]:
    """The twelve targets of an ``FF 00`` read, low byte first."""
    return tuple(
        Value(_signed(lo), "mb") if hi < 128 else Value(_signed(lo) if lo & 64 else lo & 63, "s")
        for lo, hi in zip(data[4:28:2], data[5:28:2], strict=True)
    )


def cached_profile(data: bytes) -> tuple[Value, ...] | None:
    if len(data) < 4:
        raise ValueError
    if data[:2] in (b"\xff\x01", b"\xff\xe3"):
        if len(data) < 16:
            raise ValueError
        return direct(data[4:16])
    # The app's pair loop requires a trailing byte after the last complete word.
    if data.startswith(b"\xff\0") and len(data) > 28:
        return stored_profile(data)
    return None


FAILURES = {
    241: "checksum",
    242: "sync",
    243: "mode",
    244: "checksum",
    246: "ack_timeout",
    247: "completion_timeout",
    248: "busy",
}
ERRORS = (
    "ambient",
    "maximum",
    "sensor",
    "inflation",
    "deflation_without_pump",
    "deflation_with_pump",
    "excess_pressure",
)


@dataclass(slots=True)
class ProfileReply:
    """One write, including any number of intermediate status pairs."""

    flags: bytes | None = None
    errors: bytes | None = None
    sensors: bytes | None = None
    values: tuple[Value, ...] = ()
    progress: tuple[tuple[int, Value], ...] = ()

    def feed(self, data: bytes) -> str | None:
        complete = cached_profile(data)
        if data[0] != 255:
            return None
        tag = data[1]
        body = data[4:16].ljust(12, b"\0")
        if tag in (1, 227, 230, 240, *FAILURES):
            self.values = complete or direct(body)
        if tag == 1:
            return "reported"
        if tag == 245:
            self.flags = body
        if tag in (225, 228):
            self.sensors = data[4:17].ljust(13, b"\0") if tag == 225 else body
        if tag == 226:
            if len(data) < 16:
                raise ValueError
            self.errors = body
        if tag == 227:
            if self.errors is None:
                raise ValueError
            return "errors"
        if tag == 230:
            if self.sensors is None:
                raise ValueError
            self.progress = tuple(zip(self.sensors[:12], self.values, strict=True))
            self.sensors = None
        return FAILURES.get(tag)

    def faults(self) -> list[list[str]]:
        result = []
        for i, error in enumerate(self.errors or b""):
            if self.flags is None:
                result.append(["unknown"] if error else [])
                continue
            faults = [key for bit, key in enumerate(ERRORS, 1) if error & (1 << bit)]
            if self.flags[i] & 3:
                faults.append("regulation")
            elif error or self.flags[i]:
                faults.append("unknown")
            result.append(faults)
        return result


@dataclass(frozen=True, slots=True)
class Status:
    pressures: tuple[int, ...]
    presence: tuple[bool, bool]
    states: tuple[int, int]
    occupied: int
    movement: int
    since_movement: tuple[int, int]

    @property
    def idle_and_empty(self) -> bool:
        return not (any(self.states) or any(self.presence) or self.occupied)

    @property
    def moving(self) -> bool:
        return self.movement.bit_count() >= 4

    @property
    def second_active(self) -> bool:
        return bool(self.since_movement[1] or self.states[1] or self.presence[0])


def status(data: bytes) -> Status:
    if len(data) < 18:
        raise ValueError
    other = ((data[12] & 252) | (data[13] >> 6)) * 256 + (data[15] & 240) + (data[17] >> 4)
    return Status(
        tuple(data[:12]),
        (bool(data[12] & 2), bool(data[12] & 1)),
        (data[13] & 3, (data[13] >> 2) & 3),
        _le(data[14:16]) & 4095,
        _le(data[16:18]) & 4095,
        (_le(data[18:22]), other),
    )


KINDS = ("light", "medium_1", "medium_2", "strong", "up", "down", "up_manual", "power_fault")


@dataclass(frozen=True, slots=True)
class Movement:
    identifier: int
    epoch: int
    pressures: tuple[int, ...]
    kind: str


@dataclass(slots=True)
class Session:
    identifier: int
    epoch: int
    previous_epoch: int | None
    targets: tuple[Value, ...]
    movements: list[tuple[Movement, Movement]] = field(default_factory=list)


@dataclass(slots=True)
class History:
    sessions: list[Session] = field(default_factory=list)
    remaining: int = 0
    first: Movement | None = None
    previous_epoch: int | None = None
    final: bool = False
    even_counts: bool = True

    def feed(self, data: bytes) -> bool:
        if len(data) < 20:
            raise ValueError
        key, stamp = _signed(data[0]), _le(data[4:8])
        if not self.remaining:
            if _signed(data[1]) == key + 8:
                raise ValueError
            self.even_counts &= not (data[2] & 1)
            self.remaining = _le(data[2:4]) // 2
            self.final = data[0] == data[1]
            self.sessions.append(Session(key, stamp, self.previous_epoch, direct(data[8:20])))
            carry = (data[1] ^ data[0]) < 128 and (data[1] & 127) - (data[0] & 127) > 7
            self.previous_epoch = stamp if carry else None
        else:
            index = data[1] >> 4
            half = Movement(
                key + 256 * (data[1] & 15),
                stamp,
                tuple(data[8:20]),
                KINDS[index] if index < 8 else KINDS[0],
            )
            if self.first is None:
                self.first = half
            else:
                self.sessions[-1].movements.append((self.first, half))
                self.first = None
                self.remaining -= 1
        return self.final and not self.remaining
