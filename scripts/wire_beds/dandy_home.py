"""DANDY HOME 1.0.50 (55), sealed A73 report, follow-up and corrected RECHECK.

E03/E05/E06/E10–E14 establish Nordic UART, motion words and the three
alarm dialects. RECHECK determines weekday bits and the preset mapping.
The initially empty slot, persistence across links and immediate readback
are synthetic. Motion has no feedback or storage receipt.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from scripts.wire_calls import method

from . import Notify, Recipe, Route

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
type Dialect = Literal["version_6", "box_info", "legacy"]

_QUERIES = {
    "version_6": bytes.fromhex("e28003009a"),
    "box_info": bytes.fromhex("2a000003810101"),
    "legacy": bytes.fromhex("00c0"),
}
_CLOCK_HEADERS = {
    "version_6": bytes.fromhex("e78001"),
    "box_info": bytes.fromhex("aa0000030107"),
    "legacy": bytes.fromhex("0704"),
}
_TABLE_HEADERS = {
    "version_6": bytes.fromhex("ed8003"),
    "box_info": bytes.fromhex("aa000003020701"),
    "legacy": bytes.fromhex("0705"),
}
_MOTOR_BITS = 0xCF
_PRESETS = {0x08000000, 0x1000, 0x2000, 0x40000, 0x10000, 0x8000}
_LOGICAL_POSITIONS = {1, 2, 4, 5, 6, 9}
_VERSION_6_POSITIONS = {13, 14, 16, 17, 19, 28}
_NO_ALARM = "Contract Test Bed does not support alarm status for this receiver."


def _checked(body: bytes) -> bytes:
    return body + bytes((~sum(body) & 0xFF,))


class DandyHome:
    # The controller next checks the dead link on its 300 ms motion refresh.
    loss_deadline_ms = 300

    def __init__(self, dialect: Dialect | None) -> None:
        self.dialect = dialect
        self.motion = 0
        self.clock: datetime | None = None
        self.alarm = (0, 0, 0, 0)
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.motion = 0
            self.subscribed = False
        elif action == "subscribe" and uuid == RX and self.dialect is not None:
            self.subscribed = True
        elif action == "before":
            if self.motion:
                raise ValueError("DANDY HOME movement ended without STOP")
        elif action == "write" and uuid == TX:
            if data.startswith(b"\x05\x02"):
                self._move(data)
            else:
                self._write_alarm(data, notify)
        else:
            raise ValueError(f"unexpected DANDY HOME operation {action} on {uuid}")
        return b""

    def _move(self, frame: bytes) -> None:
        if len(frame) != 7 or frame[-1]:
            raise ValueError(f"invalid DANDY HOME motion frame: {frame.hex()}")
        word = int.from_bytes(frame[2:6], "big")
        if word in _PRESETS:
            if self.motion:
                raise ValueError("DANDY HOME preset without stopping active movement")
            return  # Recall and save share a word and have no storage receipt.
        if word & ~_MOTOR_BITS:
            raise ValueError(f"unknown DANDY HOME movement word: {word:x}")
        self.motion = word

    def _write_alarm(self, frame: bytes, notify: Notify) -> None:
        dialect = self.dialect
        if dialect is None:
            raise ValueError("DANDY HOME movement-only link cannot receive an alarm write")
        if self.motion:
            raise ValueError("alarm operation during active movement")
        if frame == _QUERIES[dialect]:
            if not self.subscribed:
                raise ValueError("DANDY HOME alarm query without RX subscription")
            notify(RX, self._reply(dialect))
            return
        if dialect == "box_info" and frame == bytes.fromhex("aa000003020700000000000000"):
            # HA sends slot 0 on clear. The documented slot-1 table stays armed.
            # Ignoring the out-of-profile write is synthetic, like all table readback.
            return

        body = frame
        if dialect == "version_6":
            body = frame[:-1]
            if frame != _checked(body):
                raise ValueError(f"invalid VERSION_6 checksum: {frame.hex()}")
        clock_header, table_header = _CLOCK_HEADERS[dialect], _TABLE_HEADERS[dialect]
        if body.startswith(clock_header):
            self._set_clock(dialect, body[len(clock_header) :])
        elif body.startswith(table_header):
            self._set_alarm(dialect, body[len(table_header) :])
        else:
            raise ValueError(f"unexpected DANDY HOME {dialect} packet: {frame.hex()}")

    def _set_clock(self, dialect: Dialect, fields: bytes) -> None:
        if dialect == "version_6" and len(fields) == 6:
            year, month, day, hour, minute, second = fields
            value = datetime(1900 + year, month + 1, day, hour, minute, second)
        elif dialect != "version_6" and len(fields) == 7:
            year, month, day, weekday, hour, minute, second = fields
            value = datetime(2000 + year, month, day, hour, minute, second)
            if weekday != value.isoweekday() % 7:
                raise ValueError("DANDY HOME clock weekday does not match the date")
        else:
            raise ValueError("invalid DANDY HOME clock length")
        if not 2000 <= value.year <= 2099:
            raise ValueError("DANDY HOME clock year outside 2000–2099")
        self.clock = value

    def _set_alarm(self, dialect: Dialect, fields: bytes) -> None:
        positions = _LOGICAL_POSITIONS
        if dialect == "version_6" and len(fields) == 12:
            hour, minute, days, position = fields[:4]
            enabled, reserved = bool(days), fields[4:]
            positions = _VERSION_6_POSITIONS
        elif dialect == "box_info" and len(fields) == 6:
            days, position, enabled, hour, minute, end = fields
            reserved = (end,)
        elif dialect == "legacy" and len(fields) == 7:
            days, position, hour, minute, first, enabled, end = fields
            reserved = (first, end)
        else:
            raise ValueError("invalid DANDY HOME alarm length")

        weekdays = days & 0x7F
        valid = (
            hour < 24
            and minute < 60
            and position in positions
            and (weekdays > 0 if days & 0x80 else weekdays.bit_count() == 1)
            if days
            else (hour, minute, position) == (0, 0, 0)
        )
        if not valid or enabled != bool(days) or any(reserved):
            raise ValueError(f"invalid DANDY HOME {dialect} schedule: {fields.hex()}")
        self.alarm = hour, minute, days, position

    def _reply(self, dialect: Dialect) -> bytes:
        hour, minute, days, position = self.alarm
        if dialect == "version_6":
            return _checked(_TABLE_HEADERS[dialect] + bytes(self.alarm) + bytes(8))
        if dialect == "box_info":
            return bytes.fromhex("2a000003810001") + bytes(
                (days, position, bool(days), hour, minute, 0)
            )
        return bytes.fromhex("a50c0000") + bytes((days, position, hour, minute, 0, bool(days)))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.dialect == "version_6"
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return (
                "The receiver drops the old link during movement. The next command uses a new link."
            )
        if error != "ServiceValidationError":
            return None
        if (
            not declared
            and name in {"feet_up", "feet_down", "feet_stop"}
            and detail == "Contract Test Bed does not support separate foot movement."
        ):
            return "E05 defines three axes, including Legs, with no separate Feet axis"
        if self.dialect is None and name in {"sync_clock", "alarm:repeat"} and detail == _NO_ALARM:
            return "E03/E12 require acknowledged TX and the exact RX for clock and alarm access"
        return None


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(SERVICE, ())
    props = route.layout.get("properties", {})
    if TX not in chars or "write-without-response" not in props.get(TX, ()):
        return None
    dialect = route.receiver_options.get("alarm_dialect")
    if dialect is not None and (
        dialect not in _QUERIES
        or RX not in chars
        or "write" not in props[TX]
        or not {"notify", "indicate"}.intersection(props.get(RX, ()))
    ):
        raise ValueError("DANDY HOME test alarm route needs canonical acknowledged TX and RX")

    schedules = (
        ("once", [], "memory_1"),
        ("repeat", [0, 2, 4], "memory_3"),
        ("repeat_tue_thu_sat", [1, 3, 5], "memory_3"),
        ("clear", [], "none"),
    )
    extra = {
        f"alarm:{name}": method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": name != "clear",
                    "hour": 6,
                    "minute": 37,
                    "weekdays": weekdays,
                    "wake_action": preset,
                    "confirm_custom_position": True,
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        )
        for name, weekdays, preset in schedules
        if (dialect is not None or name == "repeat")
    }
    observed = ("sync_clock", "button:dandy_home_alarm_status_refresh", *extra)
    loss_after_ms = None
    if dialect == "version_6":
        extra["fault:link_loss"] = method("move", "back", True, 1)
        extra["after_reconnect:back_up"] = method("move_back_up")
        loss_after_ms = 155

    return Recipe(
        DandyHome(dialect),
        extra=extra,
        timed_lease=True,
        observe_after=dict.fromkeys(observed, ("alarm_status",)) if dialect else {},
        loss_after_ms=loss_after_ms,
    )
