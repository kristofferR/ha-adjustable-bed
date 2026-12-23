"""眠虫睡眠 (Mianchong Sleep) 1.0.32, com.ogawa.mianchongsleep: the bed base and the air mattress.

Commands, replies and state codes come from the frozen report. Travel times, how long
the mattress adjusts, sensor readings and the stored nights are synthetic. The model
takes the unproven cases the hard way: a motor runs until its own stop, and a lost
link stops nothing.
"""

from __future__ import annotations

from typing import Any

from scripts.wire_calls import Description, method, press, set_value, steps

from . import Notify, Recipe, Route

BED_TYPES = ("mianchong_sleep",)
NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"
VERSION = b"MODEL_V1.0_V1.0.5_X"
MOTORS = {5: (0, 1), 6: (0, -1), 7: (1, 1), 8: (1, -1)}
PRESETS = {0x0A: (30, 30), 0x0B: (20, 40), 0x0D: None, 0x0E: (60, 0)}
PRESET_MS = 3000
PART = 241


def encode(command: int, payload: bytes) -> bytes:
    body = bytes((0xAA, 0xAA, 1, 1, command)) + payload
    out = bytearray(b"\x7e") + body[:5]
    for byte in payload + bytes((sum(body) % 256,)):
        out += {0x7E: b"\x5e\x7d", 0x5E: b"\x5e\x5d"}.get(byte, bytes((byte,)))
    return bytes(out) + b"\x7e"


def decode(data: bytes) -> tuple[int, bytes]:
    if data[:5] != b"\x7e\xaa\xaa\x01\x01" or data[-1:] != b"\x7e" or 0x7E in data[1:-1]:
        raise ValueError(f"not a Mianchong frame: {data.hex()}")
    body = data[1:-1].replace(b"\x5e\x7d", b"\x7e").replace(b"\x5e\x5d", b"\x5e")
    if sum(body[:-1]) % 256 != body[-1]:
        raise ValueError(f"wrong sum: {data.hex()}")
    return body[4], body[5:-1]


def night(date: str, first: int, second: int) -> bytes:
    """One stored day: a date, a separator and two values a minute."""
    return date.encode() + b"," + bytes((first,)) * 1440 + bytes((second,)) * 1440


class Product:
    """What both products answer alike."""

    def __init__(self) -> None:
        self.ready = False
        self.clocks: list[int] = []
        self.codes: list[bytes] = []
        self.beats = 0
        self.now = 0
        self.accepts = True
        self.silent = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self.now = now_ms
        if action == "subscribe" and uuid == NOTIFY:
            self.ready = True
        elif action == "disconnect":
            self.ready = False
        elif action == "write" and uuid == WRITE:
            if not self.ready:
                raise ValueError("written before the subscription")
            command, payload = decode(data)
            if command == 0x02 and not payload:
                self.beats += 1
                return b""
            replies = self.common(command, payload)
            for reply in () if self.silent else replies:
                notify(NOTIFY, encode(command, reply))
        elif action == "before":
            self.idle()
        else:
            raise ValueError(f"unexpected {action} on {uuid}")
        return b""

    def common(self, command: int, payload: bytes) -> list[bytes]:
        if command == 0x00 and len(payload) == 4:
            self.clocks.append(int.from_bytes(payload, "little"))
            return [VERSION.ljust(48, b"\0")]
        if command == 0x01 and len(payload) == 12 and payload.isascii():
            self.codes.append(payload)
            return [b"\0" if self.accepts else b"\1"]
        return self.command(command, payload)

    def command(self, command: int, payload: bytes) -> list[bytes]:
        raise NotImplementedError

    def idle(self) -> None:
        """Check that the last command left nothing unfinished."""


class Base(Product):
    loss_deadline_ms = 450

    def __init__(self, direction: int) -> None:
        super().__init__()
        self.direction, self.any_direction = direction, False
        self.mode, self.since, self.started = 2, 0, 0
        self.position = [0, 0]
        self.saved = (10, 10)
        self.settings = 0
        self.alarms = [bytes((7, 30, 0xFC, 1)), bytes((22, 59, 0x7F, 2))]
        self.vitals = bytes((4, 62, 14, 0))
        self.lost = self.dropped = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.now = now_ms
            # Only what this controller started is known to need its stop.
            self.lost = self.dropped = self.running and self.mode == self.started
        elif action == "write" and self.lost:
            _, payload = decode(data)
            if payload[1:3] != (bytes((self.mode, 1)) if self.mode in MOTORS else b"\x03\x00"):
                raise ValueError("a new link starts with the stop the old one owed")
            self.lost = False
        return super().respond(action, uuid, data, now_ms, notify)

    @property
    def running(self) -> bool:
        self.travel()
        return self.mode not in (2, 3, 0x11)

    def idle(self) -> None:
        if self.running and not self.lost:
            raise ValueError(f"the bed was left in mode {self.mode:02X}")

    def travel(self) -> None:
        """Move with time. Only a preset ends by itself."""
        passed = self.now - self.since
        if self.mode in MOTORS:
            motor, way = MOTORS[self.mode]
            self.position[motor] = min(60, max(0, self.position[motor] + way * passed // 100))
            self.since += passed // 100 * 100
        elif self.mode in (1, 4):
            self.mode = 4 if passed < 2000 else 1
            if passed >= PRESET_MS:
                self.mode, self.position = 2, [0, 0]
        elif self.mode in PRESETS and passed >= PRESET_MS:
            self.position = list(PRESETS[self.mode] or self.saved)
            self.mode = 2

    def command(self, command: int, payload: bytes) -> list[bytes]:
        self.travel()
        if command == 0x20 and len(payload) == 5:
            return [self.operate(payload)]
        if command == 0x22 and not payload:
            return [b"".join(self.alarms).ljust(20, b"\0")]
        if command == 0x21 and len(payload) == 20:
            rows = [payload[i : i + 4] for i in range(0, 20, 4)]
            used = [row for row in rows if any(row)]
            if rows != used + [bytes(4)] * (5 - len(used)):
                raise ValueError("the app leaves no gap between alarms")
            if any(row[0] > 23 or row[1] > 59 or row[3] != n for n, row in enumerate(used, 1)):
                raise ValueError("invalid alarm")
            self.alarms = used
            return [b"\1"]
        if command == 0x14 and not payload:
            return [self.vitals]
        return [self.history(command, payload)]

    def operate(self, payload: bytes) -> bytes:
        direction, operation, argument, *rest = payload
        if any(rest) or direction != self.direction and not self.any_direction:
            raise ValueError("wrong direction byte or arguments")
        if operation == 0x14 and argument < 16:
            self.settings = argument
        elif operation in MOTORS and argument == 1:
            if self.mode == operation:
                self.mode = 2
        elif argument:
            raise ValueError("this operation has no argument")
        elif operation == 0x00:
            return bytes((direction, 0, self.mode, self.settings))
        elif operation == 0x03:
            # The app only stops its motors with their own second tap.
            if self.mode not in MOTORS:
                self.mode = 3
        elif operation == 0x0C:
            self.saved = (self.position[0], self.position[1])
            return bytes((direction, 0x0C, 1))
        elif operation in (4, 0x11, *MOTORS, *PRESETS):
            self.mode = self.started = operation
            self.since = self.now
        else:
            raise ValueError(f"the app has no operation {operation:02X}")
        return payload

    def history(self, command: int, payload: bytes) -> bytes:
        stored = {
            0x11: [night("2026-01-01", 2, 0)], 0x16: [night("2026-01-01", 58, 13)],
            0x13: [night("1970-01-01", 1, 1)], 0x18: [night("1970-01-01", 64, 15)],
        }
        if command in (0x10, 0x15) and not payload:
            return b"\0"
        if command in (0x11, 0x16) and len(payload) == 2:
            day, part = payload
            records = stored[command]
            if day >= len(records):
                return bytes((day, 0))
            parts = [records[day][i : i + PART] for i in range(0, len(records[day]), PART)]
            data = parts[part]
            return bytes((day, len(parts), part, len(data), 0)) + data
        if command in (0x13, 0x18) and len(payload) == 1:
            record = stored[command][0]
            parts = [record[i : i + PART] for i in range(0, len(record), PART)]
            data = parts[payload[0]]
            return bytes((len(parts), payload[0], len(data), 0)) + data
        raise ValueError(f"the app sends no command {command:02X} here")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError" and self.dropped:
            return "The link dropped while a motor ran. Its stop is owed to the next link."
        if error == "ServiceValidationError" and "memory preset" in detail:
            return "The bed saves one position."
        return None


class Mattress(Product):
    def __init__(self) -> None:
        super().__init__()
        self.work, self.firmness, self.aid = 1, 1, 0
        self.zones = [5, 4, 6, 5, 7, 5]
        self.until, self.since = 0, 0
        self.faults = 0

    def command(self, command: int, payload: bytes) -> list[bytes]:
        if self.work in (2, 5) and self.now - self.since >= 2000:
            self.work += 1
        if self.aid and self.until and self.now >= self.until:
            self.aid = self.until = 0
        if command == 0x20 and len(payload) == 11:
            work, firmness, aid = payload[:3]
            seconds = payload[3] + payload[4] * 256
            zones = list(payload[5:])
            if (
                work not in (0, 2, 5) or firmness > 2 or aid > 2
                or seconds not in (0, 900, 1200, 1800)
                or not all(1 <= zone <= 10 for zone in zones)
            ):
                raise ValueError("invalid mattress state")
            self.work, self.firmness, self.aid, self.zones = work, firmness, aid, zones
            self.until = self.now + seconds * 1000 if aid and seconds else 0
            self.since = self.now
            return [b"\1"]
        if command == 0x21 and not payload:
            left = max(0, self.until - self.now) // 1000
            return [
                bytes((self.work, self.firmness, self.aid)) + left.to_bytes(2, "little")
                + bytes(self.zones) + bytes((10, 20, 30, 40, 50, 60, self.faults))
            ]
        raise ValueError(f"the app sends no command {command:02X} to the mattress")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error == "ServiceValidationError" and "does not support" in detail and not declared:
            return "The air mattress has no motors or positions."
        return None


def _alarm(slot: int, *, enabled: bool, **values: Any) -> Description:
    alarm = {
        "enabled": enabled, "slot": slot, "hour": 0, "minute": 0, "weekdays": [],
        "time_provided": bool(values), "reference_time": "local_start", "record_identity": None,
    }
    return method("configure_alarm", {"alarm": alarm | values})


def build(route: Route) -> Recipe | None:
    if route.bed_type != "mianchong_sleep":
        return None
    connect = ("async_on_connect", "async_after_connect", "async_refresh_diagnostics")
    if route.variant == "air_mattress":
        return Recipe(
            Mattress(), connect=connect, blocked_hold=True,
            extra={
                "sleep_aid": steps(
                    set_value("select", "mianchong_sleep_aid_timer", "15"),
                    set_value("select", "mianchong_sleep_aid", "wave"),
                    set_value("select", "mianchong_firmness", "firm"),
                    set_value("select", "mianchong_sleep_aid_timer", "30"),
                    set_value("select", "mianchong_sleep_aid", "off"),
                ),
                "zones": steps(
                    set_value("switch", "mianchong_adaptive", True),
                    set_value("number", "mianchong_zone_1", 10),
                    set_value("select", "mianchong_firmness", "soft"),
                    set_value("number", "mianchong_zone_6", 1),
                ),
            },
        )
    return Recipe(
        Base(int(route.receiver_options["direction"])), connect=connect,
        renew=(1200, 800), loss_after_ms=450,
        extra={
            "alarm:change": _alarm(1, enabled=True, hour=8, minute=0, weekdays=[0, 1, 2, 3, 4, 5]),
            "alarm:add": _alarm(3, enabled=False, hour=6, minute=0, weekdays=[5, 6]),
            "alarm:off": _alarm(1, enabled=False),
            "alarm:on": method("switch_alarm", 2, True),
            "alarm:delete": method("delete_alarm", 1),
            "alarm:list": method("alarm_list"),
            "history": method("sleep_history"),
            "settings": steps(
                set_value("switch", "mianchong_anti_snore", True),
                method("set_automatic_light", True),
                method("set_massage_intensity", "all", 3),
                set_value("switch", "mianchong_anti_snore", False),
            ),
            "sleep_program": steps(
                set_value("switch", "mianchong_sleep_program", True),
                set_value("switch", "mianchong_sleep_program", False),
            ),
            "saved_position": steps(
                press("program_memory_1"), press("mianchong_entertainment"),
            ),
            "fault:link_loss": method("hold_control", "back_up", 1200),
            "after_reconnect:legs": method("move_legs_up"),
        },
    )
