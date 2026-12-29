"""Packet fields used by the RMControl 21.4.1 route."""

from datetime import datetime

from ...codec import richmat as codec
from .protocol import Notification, NotificationBuffer, RepeatAlarm, _decode_common, _decode_extra

_QUERIES = {
    "deviceFunctionItemExitLimit": (0x02, 1),
    "deviceFunctionItemCheckClock": (0x08, 1),
    "deviceFunctionItemCheckLight": (0x0A, 0),
}


def action_frame(opcode: int, side: int, nordic: bool, action: str = "") -> bytes:
    if nordic:
        return bytes((opcode,))
    function, operand = _QUERIES.get(action, (1, opcode))
    return codec.frame(0x6E, function, operand, side)


def alarm_clock(now: datetime) -> tuple[bytes, bytes]:
    offset = now.utcoffset()
    if offset is None:
        raise ValueError("Alarm time synchronization requires an aware datetime")
    epoch = int(now.timestamp())
    if epoch < 0 or not 1970 <= now.year <= 2225:
        raise ValueError("Alarm time is out of range")
    seconds = bytes.fromhex(f"{epoch:08x}"[:8])
    unsigned_zone = int(offset.total_seconds() / 3600) & 0xFFFFFFFF
    zone = int(f"{unsigned_zone:02x}"[:2], 16)
    return (
        codec.record_len_20(8, 2, 1, (*seconds, zone)),
        codec.calendar(now, build=codec.record_len_20),
    )


def repeat_alarm(alarm: RepeatAlarm) -> bytes:
    """The extended record replaces its action byte and can append a trailer."""
    return codec.record_len_20(
        5,
        1,
        1,
        (
            alarm.alarm_id,
            alarm.kind,
            alarm.hour,
            alarm.minute,
            0 if alarm.kind == 1 else alarm.command,
            alarm.repeat_mask,
            *(alarm.extra if alarm.kind == 1 else ()),
        ),
    )


def _motor(command: int, operation: int, payload: bytes) -> Notification | None:
    if operation not in (2, 3) or not payload:
        return None
    if command == 2 and payload[0] == 0:
        if len(payload) < 4:
            return None
        return Notification(
            "motor_height",
            {
                "height": int.from_bytes(payload[1:3], "big") / 10,
                "type": payload[3],
                "angle": payload[4] if len(payload) >= 5 else -1,
                "monitor_height": int.from_bytes(payload[5:7], "big") / 10
                if len(payload) >= 7
                else 0,
            },
        )
    if command not in (2, 3) or len(payload) % 3:
        return None
    field = "travel" if command == 2 else "angle"
    return Notification(
        "motor_" + field,
        {
            "positions": tuple(payload[::3]),
            field: tuple(
                int.from_bytes(payload[i + 1 : i + 3], "big") for i in range(0, len(payload), 3)
            ),
        },
    )


class Notifications2141(NotificationBuffer):
    """Accept the current record order without mixing in earlier motor semantics."""

    def _frame_length(self) -> int:
        header = self._buffer[1]
        if self._buffer[2] == 0x20:
            return header if header >= 7 else 0
        return 5

    def decode(self, frame: bytes) -> Notification | None:
        if len(frame) == 5:
            if frame[1] == 0x90 and frame[2] >> 4 == 3:
                return Notification(
                    "motor_angle", {"positions": ((frame[2] >> 2) & 3,), "angle": (frame[3],)}
                )
            return _decode_common(frame)
        if frame[2] != 0x20 or frame[1] != len(frame):
            return None
        domain, command, operation = frame[3:6]
        if domain == 1:
            return _motor(command, operation, frame[6:-1])
        return _decode_extra(frame)
