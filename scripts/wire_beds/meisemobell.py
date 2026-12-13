"""MeiseMobell 1.2.8 (30), frozen report unit 140 and its BLE addendum.

The two transports, live controls and cadence come from E3-E7. E8/E9
provide the clock, alarm writes, queries and receive fields. Initial alarm
values and ignored reply bytes are synthetic. Queries alone emit reports.
The startup clock check pins the app's order for this simulated session.
The receiver has no measured positions. Held gestures end on STOP, while
memory save, reset, light effects and alarm firing remain hardware-unverified.
"""

from datetime import datetime
from typing import Literal

from scripts.wire_calls import method

from . import Notify, Recipe, Route

type Protocol = Literal["15_22_15a", "24_xx_xx"]

_SIG = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_P1_CONTROLS = {
    "0100000000": "head_up", "0200000000": "head_down",
    "0400000000": "foot_up", "0800000000": "foot_down",
    "0080000000": "anti_snore", "0000010000": "memory_1",
    "0000040000": "memory_2", "0040000000": "tv",
    "0010000000": "zero_g", "0000000800": "flat",
    "0000020000": "light", "0010000800": "reset",
}
_P2_CONTROLS = {
    "0000000100": "head_up", "0000000200": "head_down",
    "0000000400": "foot_up", "0000000800": "foot_down",
    "0000800000": "anti_snore", "0001000000": "memory_1",
    "0004000000": "memory_2", "0000400000": "tv",
    "0000100000": "zero_g", "0800000000": "flat",
    "0002000000": "light", "0800100000": "reset",
}
_ALARM_ERROR = "Choose alarm slot 1 or 2 and one of this profile’s wake actions."


class Meisemobell:
    def __init__(self, protocol: Protocol) -> None:
        self.p1 = protocol == "15_22_15a"
        self.writer, self.notifier = (
            ("0000ffe9" + _SIG, "0000ffe4" + _SIG)
            if self.p1
            else ("6e400002" + _UART, "6e400003" + _UART)
        )
        self.controls = _P1_CONTROLS if self.p1 else _P2_CONTROLS
        self.alarms = (
            [bytes.fromhex("061e8211"), bytes.fromhex("072d8413")]
            if self.p1
            else [bytes.fromhex("061e8205"), bytes(4)]
        )
        self.clock: datetime | None = None
        self.subscribed = False
        self.held: str | None = None
        self.last_control_ms: int | None = None

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if action == "before":
            if self.held is not None:
                raise ValueError(f"MeiseMobell {self.held} ended without STOP")
            self.last_control_ms = None
        elif action == "disconnect":
            self.subscribed = False
            self.clock = None
            self.held = None
            self.last_control_ms = None
        elif action == "subscribe" and uuid == self.notifier:
            self.subscribed = True
        elif action == "write" and uuid == self.writer and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected MeiseMobell {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if not data or (self.p1 and sum(data) % 256 != 255):
            raise ValueError(f"invalid MeiseMobell checksum: {data.hex()}")
        if self.p1 and len(data) == 10 and data.startswith(b"\xe7\x80\x01"):
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
        elif not self.p1 and len(data) == 9 and data.startswith(b"\x07\x04"):
            year, month, day, weekday, hour, minute, second = data[2:]
            clock = datetime(2000 + year, month, day, hour, minute, second)
            if clock.isoweekday() != weekday:
                raise ValueError("invalid MeiseMobell ISO weekday")
            self.clock = clock
        elif self.clock is None:
            raise ValueError("MeiseMobell control before startup clock")
        elif self.p1 and len(data) == 9 and data.startswith(b"\xe6\xfe\x16"):
            self._control(data[3:8], now_ms)
        elif not self.p1 and len(data) == 7 and data.startswith(b"\x05\x02"):
            self._control(data[2:], now_ms)
        elif self.p1 and data == b"\xe1\x80\x03\x9b":
            notify(self.notifier, b"\xed\x80\x03" + b"".join(self.alarms) + b"\0")
        elif not self.p1 and data in (b"\x00\xc0", b"\x00\xd0"):
            index = int(data[1] == 0xD0)
            hour, minute, week, kind = self.alarms[index]
            reply = bytes((0xA5, 0x0C + index, 0, 0, week, kind, hour, minute, 0, int(bool(week))))
            notify(self.notifier, reply)
        elif self.p1 and len(data) == 16 and data[:3] == b"\xed\x80\x03" and data[11:15] == bytes(4):
            records = (data[3:7], data[7:11])
            for record in records:
                self._validate_alarm(record)
            self.alarms[:] = records
        elif not self.p1 and len(data) == 9 and data[0] == 7 and data[1] in (5, 6):
            week, kind, hour, minute, reserved, enabled, tail = data[2:]
            if reserved or tail or enabled not in (0, 1) or (not enabled and any(data[2:])):
                raise ValueError("invalid MeiseMobell slot flags")
            if enabled and not week & 0x7F:
                raise ValueError("enabled MeiseMobell slot has no weekday")
            record = bytes((hour, minute, week, kind))
            self._validate_alarm(record)
            self.alarms[data[1] - 5] = record
        else:
            raise ValueError(f"unexpected MeiseMobell frame: {data.hex()}")

    def _validate_alarm(self, record: bytes) -> None:
        hour, minute, week, kind = record
        valid_kinds = (28, 17, 19, 13, 16, 15) if self.p1 else (9, 5, 6, 1, 4, 3)
        if hour > 23 or minute > 59 or (kind not in valid_kinds and (kind or week & 0x7F)):
            raise ValueError(f"invalid MeiseMobell alarm fields: {record.hex()}")

    def _control(self, payload: bytes, now_ms: int) -> None:
        if not any(payload):
            self.held = self.last_control_ms = None
            return
        command = self.controls.get(payload.hex())
        if command is None or (self.held is not None and self.held != command):
            raise ValueError(f"unexpected MeiseMobell gesture: {payload.hex()}")
        cadence = 200 if command == "reset" else 300
        if self.last_control_ms is not None and now_ms - self.last_control_ms != cadence:
            raise ValueError(f"unexpected MeiseMobell {command} cadence at {now_ms} ms")
        # The reset stream ends without sending STOP.
        self.held = None if command == "reset" else command
        self.last_control_ms = now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared or error != "ServiceValidationError" or detail != _ALARM_ERROR:
            return None
        return {
            "probe:alarm_slot_3": "Both app routes expose exactly two alarm records.",
            "probe:alarm_wake_lounge": "Neither app route has an alarm action for lounge.",
        }.get(name)


def build(route: Route) -> Recipe | None:
    if route.variant not in ("15_22_15a", "24_xx_xx"):
        return None
    slot_1 = {
        "enabled": True, "slot": 1, "hour": 7, "minute": 45, "time_provided": True, "weekdays": [],
        "wake_action": "anti_snore", "reference_time": "local_start", "record_identity": None,
    }
    slot_2 = {**slot_1, "slot": 2, "hour": 6, "minute": 30, "weekdays": [0, 6], "wake_action": "memory_2"}
    return Recipe(
        Meisemobell(route.variant),
        renew=(1300, 700),
        extra={
            "set_alarm:slot_2": method("configure_alarm", {"alarm": slot_2}),
            "set_alarm:slot_1": method("configure_alarm", {"alarm": slot_1}),
            "set_alarm:disable_slot_1": method("configure_alarm", {"alarm": {**slot_1, "enabled": False}}),
            "probe:alarm_slot_3": method("configure_alarm", {"alarm": {**slot_1, "slot": 3}}),
            "probe:alarm_wake_lounge": method("configure_alarm", {"alarm": {**slot_1, "wake_action": "lounge"}}),
        },
    )
