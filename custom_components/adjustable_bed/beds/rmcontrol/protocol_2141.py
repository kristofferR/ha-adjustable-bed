"""Packet fields used by the RMControl 21.4.1 route."""

from dataclasses import replace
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
    zone = int(offset.total_seconds() / 3600) & 0xFF
    return (
        codec.record_len_20(8, 2, 1, (*seconds, zone)),
        codec.calendar(now, build=codec.record_len_20),
    )


def countdown_minutes(when: datetime, now: datetime) -> int:
    """Count whole minutes, retrying one day ahead for a nonpositive result."""
    seconds = int(when.timestamp()) - int(now.timestamp())
    minutes = int(seconds / 60)
    return minutes if minutes > 0 else int((seconds + 86400) / 60)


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


def toggle_alarm(alarm: RepeatAlarm, enabled: bool) -> bytes:
    """The list switch retains the alarm fields and sends an empty trailer."""
    return repeat_alarm(
        replace(alarm, repeat_mask=(alarm.repeat_mask & 0xFE) | int(enabled), extra=b"")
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
        notice = _decode_current(frame)
        if notice is not None and notice.kind in {"press_mode", "fan", "aroma", "heating"}:
            return Notification(notice.kind, {**notice.values, "branch": frame[4]})
        return notice


def _decode_current(frame: bytes) -> Notification | None:
    domain, command, operation = frame[3:6]
    payload = frame[6:-1]
    if domain == 1:
        return _motor(command, operation, payload)
    if domain == 10 and command in range(1, 7):
        return Notification("diagnostic", {"branch": command, "record": tuple(frame)})
    if domain == 17 and operation in (2, 3) and len(payload) >= 3:
        if command == 2:
            timer = int.from_bytes(payload[1:3], "big")
            return Notification(
                "heating",
                {
                    "position": payload[0],
                    "timer_type": 0 if timer == 0 else 1 if timer == 0xFFFF else 2,
                    "timer_value": timer if timer not in (0, 0xFFFF) else 0,
                },
            )
        if command == 3:
            return Notification("heating", {"position": payload[0], "temperature": payload[2]})
    if domain == 13 and operation in (2, 3):
        minimum = {1: 8, 2: 10, 5: 10, 6: 8, 7: 21, 8: 8, 9: 12}.get(command)
        if minimum is not None and len(frame) >= minimum:
            # The parser emits an empty model, with no bound field values.
            return Notification("blanket", {"branch": command})
    if operation in (2, 3) and (
        domain == 16
        and command == 2
        and len(payload) >= 3
        or domain == 17
        and command == 5
        and payload
    ):
        return Notification("aroma" if domain == 16 else "heating", {"record": tuple(frame)})
    notification = _decode_extra(frame)
    if notification is not None and notification.kind == "repeat_alarm":
        if operation == 3:
            return Notification("alarm_escalation", notification.values)
    return notification
