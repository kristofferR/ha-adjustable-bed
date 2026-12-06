"""P1 framing for Langjue bed apps."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, IntEnum
from typing import Final


class Op(IntEnum):
    MOTION = 0x01
    PRESET = 0x02
    SAVE = 0x04
    LIGHT = 0x10
    READ_LIGHT = 0x18
    MASSAGE_LEVEL = 0x20
    MASSAGE_PATTERN = 0x21
    MASSAGE_TIMER = 0x22
    READ_MASSAGE_LEVEL = 0x28
    READ_MASSAGE_TIME = 0x29
    READ_MASSAGE_STATE = 0x2A
    CLOCK = 0x30
    WRITE_ALARM = 0x31
    READ_ALARM = 0x32
    HANDSHAKE = 0x81
    VERSION = 0x82
    RELEASE_DATE = 0x83


class WireFormat(Enum):
    COMFORT = "comfort"
    ALYA = "alya"
    REST_ASSIST = "rest_assist"


NEUTRAL: Final = 0x83


def frame(
    op: Op, argument: int = 0, payload: bytes = b"", *, vector_size: int = 0,
    wire: WireFormat = WireFormat.COMFORT,
) -> bytes:
    """Encode the P1 payload sum and the caller's two explicit header fields."""
    header = 0xAA if wire is WireFormat.REST_ASSIST else 0x55
    return bytes((header, sum(payload) & 0xFF, vector_size, 0, op, argument)) + payload


def bed_frame(op: Op, argument: int = 0, payload: bytes = b"", *, wire: WireFormat) -> bytes:
    """Encode a with-response command, including Alya's extra reserved byte."""
    if wire is WireFormat.ALYA:
        return bytes((0x55, sum(payload) & 0xFF, 0, 0, 0, op, argument)) + payload
    return frame(op, argument, payload, wire=wire)


def handshake(*, wire: WireFormat = WireFormat.COMFORT) -> bytes:
    return bed_frame(Op.HANDSHAKE, 8, bytes.fromhex("000200007efa1cf7"), wire=wire)


def motion(
    count: int, axis: int | None = None, *, up: bool = False, wire: WireFormat = WireFormat.COMFORT
) -> bytes:
    return motion_vector(count, {} if axis is None else {axis: up}, wire=wire)


def motion_vector(count: int, axes: Mapping[int, bool], *, wire: WireFormat) -> bytes:
    if not 1 <= count <= 99 or any(not 0 <= axis < count for axis in axes):
        raise ValueError("Invalid Langjue motion vector")
    payload = bytearray([NEUTRAL] * count)
    for axis, up in axes.items():
        payload[axis] = 0x85 if up else 0x68
    if wire in (WireFormat.ALYA, WireFormat.REST_ASSIST):
        return frame(Op.MOTION, count, bytes(payload), vector_size=1, wire=wire)
    return frame(Op.MOTION, 1, bytes(payload), vector_size=count)


def preset(mode: int, *, save: bool = False, wire: WireFormat = WireFormat.COMFORT) -> bytes:
    return frame(Op.SAVE if save else Op.PRESET, 1, bytes((mode,)), wire=wire)


def payload_frame(op: Op, payload: bytes = b"") -> bytes:
    """Encode Luna's length-counted variant with a zero reserved header."""
    return frame(op, len(payload), payload)


def payload_motion(count: int, directions: bytes = b"") -> bytes:
    """Prefix the negotiated count and retain every supplied direction."""
    return payload_frame(Op.MOTION, bytes((count,)) + directions.ljust(count, bytes((NEUTRAL,))))


def light(enabled: bool, *, wire: WireFormat = WireFormat.COMFORT) -> bytes:
    return frame(Op.LIGHT, 1, bytes((1 if enabled else 2,)), wire=wire)


def massage_level(zone: int, level: int, *, wire: WireFormat = WireFormat.COMFORT) -> bytes:
    if zone not in (1, 2) or level not in range(4):
        raise ValueError("Choose head or foot and a level from 0 to 3")
    return bed_frame(Op.MASSAGE_LEVEL, 2, bytes((zone, level)), wire=wire)


def clock(now: datetime, *, wire: WireFormat = WireFormat.COMFORT) -> bytes:
    return bed_frame(
        Op.CLOCK, 4, bytes((now.weekday(), now.hour, now.minute, now.second)), wire=wire
    )


def alarm(
    action: int, weekdays: tuple[int, ...], hour: int, minute: int,
    *, wire: WireFormat = WireFormat.COMFORT,
) -> bytes:
    if (
        action not in range(3, 13)
        or any(day not in range(7) for day in weekdays)
        or len(set(weekdays)) != len(weekdays)
        or hour not in range(24)
        or minute not in range(60)
    ):
        raise ValueError("Invalid Langjue alarm")
    return bed_frame(
        Op.WRITE_ALARM,
        8,
        bytes(
            (0, 1, 2 if weekdays else 1, action, sum(1 << day for day in weekdays), hour, minute, 0)
        ),
        wire=wire,
    )


def has_alarm(payload: bytes, *, wire: WireFormat) -> bool:
    if wire is WireFormat.REST_ASSIST:
        # The app reads through minute and keeps the entire tail for toggles.
        return len(payload) >= 7 and payload[2] != 0 and payload[3] != 0
    return len(payload) == 8 and payload[1] in (0, 1)


def alarm_enabled(
    payload: bytes, enabled: bool, *, wire: WireFormat = WireFormat.COMFORT
) -> bytes:
    """Edit the live reply without reconstructing its other fields."""
    if not has_alarm(payload, wire=wire):
        raise ValueError("The bed did not report a recognized alarm record")
    return bed_frame(
        Op.WRITE_ALARM, 8, payload[:1] + bytes((int(enabled),)) + payload[2:], wire=wire
    )


@dataclass(frozen=True, slots=True)
class Notification:
    op: Op
    payload: bytes

    @property
    def decimal_value(self) -> int | None:
        """The app parses these hex-formatted tokens as decimal digits."""
        token = f"{self.payload[0]:02x}" if self.payload else ""
        return int(token) if token.isdecimal() else None

    @property
    def massage_level(self) -> tuple[str, int] | None:
        if self.op is not Op.READ_MASSAGE_LEVEL or len(self.payload) < 2:
            return None
        return ("head" if self.payload[0] == 1 else "foot", self.payload[1])


def notification(data: bytes, *, wire: WireFormat = WireFormat.COMFORT) -> Notification | None:
    """Dispatch by opcode without applying the outbound checksum to replies."""
    if len(data) < 6 or (wire is not WireFormat.REST_ASSIST and data[0] != 0x55):
        return None
    try:
        op = Op(data[4])
    except ValueError:
        return None
    return Notification(op, data[6:])


class PayloadNotifications:
    """Accumulate and validate the length and payload sum of Luna replies."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> tuple[Notification, ...]:
        if len(self._buffer) + len(data) > 4096:
            self._buffer.clear()
        self._buffer.extend(data)
        replies = []
        while self._buffer:
            start = self._buffer.find(b"\x55")
            if start < 0:
                self._buffer.clear()
                break
            del self._buffer[:start]
            if len(self._buffer) < 6:
                break
            end = 6 + self._buffer[5]
            if len(self._buffer) < end:
                break
            payload = bytes(self._buffer[6:end])
            if self._buffer[1] != sum(payload) & 0xFF:
                del self._buffer[0]
                continue
            if self._buffer[4] in Op:
                replies.append(Notification(Op(self._buffer[4]), payload))
            del self._buffer[:end]
        return tuple(replies)
