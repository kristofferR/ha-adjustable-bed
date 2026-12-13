"""MattressPoint 1.0.3 (5), P1, on BOX2422 and BOX2442.

The command table and follow-up Q1–Q5/Q7 establish the UART roles, box gates,
300 ms holds, STOP, and the massage/alarm report fields. Initial state, levels
on power-up, timer cycle/countdown and immediate query readback are synthetic.
No motor position, saved-position acknowledgement or hardware watchdog is
inferred. The phone can overwrite delayed STOP and alarm writes through its
shared buffer. This receiver handles the bytes actually delivered over BLE.
"""

from __future__ import annotations

from datetime import datetime

from scripts import wire_calls

from . import Notify, Recipe, Route

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

_MOTORS = {1, 2, 4, 5, 8, 10}
_EXTRA_MOTORS = {16, 32, 64, 128}
_COMMON_PRESETS = {b"\x08\0\0", b"\0\0\x10", b"\x08\0\x10"}
_EXTRA_PRESETS = {b"\0\0\x20", b"\0\0\x40", b"\0\0\x80"}
_MASSAGE_ADJUST = {
    b"\0\0\x08": (0, 1), b"\0\x80\0": (0, -1),
    b"\0\0\x04": (1, 1), b"\x01\0\0": (1, -1),
    b"\x10\0\0": (2, 1), b"\x04\0\0": (2, -1),
}
_MASSAGE_KEYS = ("timer", "head_up", "head_down", "foot_up", "foot_down", "wave_up", "wave_down")
_BUTTONS = tuple(f"mattresspoint_{key}" for key in _MASSAGE_KEYS)
_INACTIVE_PROBES = {"hold_massage_timer", *(f"button:{key}" for key in _BUTTONS)}


class MattressPoint:
    def __init__(self, box: str) -> None:
        self.box = box
        self.held: bytes | None = None
        self.light = False
        self.levels = [0, 0]
        self.mode = 0
        self.minutes = 0
        self.expires_ms = 0
        self.clock: datetime | None = None
        self.alarm = bytes(4)
        self.alarm_enabled = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            # Each completed Position-page command in this plan must release.
            if self.held is not None:
                raise ValueError("MattressPoint motion or light gesture ended without STOP")
            return b""
        if action == "disconnect" or (action in {"subscribe", "unsubscribe"} and uuid == RX):
            return b""
        if action != "write" or uuid != TX:
            raise ValueError(f"unexpected MattressPoint operation {action} on {uuid}")

        if self.expires_ms and now_ms >= self.expires_ms:
            self._massage_off()
        if data == b"\0\xb0":
            remaining = max(0, (self.expires_ms - now_ms + 999) // 1000)
            notify(RX, b"\xa5\x0b\x0e\0" + remaining.to_bytes(2, "big")
                   + bytes((self.mode, self.levels[0] * 2, self.levels[1] * 2)))
        elif data == b"\0\xc0":
            notify(RX, b"\xa5\x0c\x0e\0" + self.alarm + bytes((0, self.alarm_enabled)))
        elif len(data) == 7 and data[:2] == b"\x05\x02" and data[-1] == 0:
            self._control(data[2:6], now_ms)
        elif len(data) == 9 and data[:2] == b"\x07\x04":
            year, month, day, weekday, hour, minute, second = data[2:]
            clock = datetime(2000 + year, month, day, hour, minute, second)
            if weekday != clock.isoweekday():
                raise ValueError("MattressPoint clock weekday disagrees with the date")
            self.clock = clock
        elif len(data) == 9 and data[:2] == b"\x07\x05":
            self._set_alarm(data[2:])
        else:
            raise ValueError(f"unknown MattressPoint frame {data.hex()}")
        return b""

    def _control(self, key: bytes, now_ms: int) -> None:
        flags, motor = key[:3], key[3]
        if key == bytes(4):
            self.held = None
        elif key == b"\0\x02\0\0":
            self.light = not self.light
            self.held = key
        elif (
            flags == bytes(3) and (motor in _MOTORS or self.box == "BOX2442" and motor in _EXTRA_MOTORS)
            or motor == 0 and (flags in _COMMON_PRESETS or self.box == "BOX2422" and flags in _EXTRA_PRESETS)
        ):
            self.held = key
        elif key == b"\0\0\x01\0":
            if not any(self.levels):
                self.levels = [1, 2]
                self.mode = 4
                self._start_timer(10, now_ms)
        elif key == b"\x02\0\0\0":
            self._massage_off()
        elif motor == 0 and (flags == b"\0\0\x02" or flags in _MASSAGE_ADJUST):
            self._adjust_massage(flags, now_ms)
        else:
            raise ValueError(f"unknown MattressPoint {self.box} control {key.hex()}")

    def _start_timer(self, minutes: int, now_ms: int) -> None:
        self.minutes = minutes
        self.expires_ms = now_ms + minutes * 60_000

    def _massage_off(self) -> None:
        self.levels = [0, 0]
        self.mode = self.minutes = self.expires_ms = 0

    def _adjust_massage(self, flags: bytes, now_ms: int) -> None:
        if not any(self.levels):
            raise ValueError("MattressPoint received a massage adjustment while off")
        if flags == b"\0\0\x02":
            self._start_timer(self.minutes % 30 + 10, now_ms)
            return
        index, step = _MASSAGE_ADJUST[flags]
        if index == 2:
            self.mode = (self.mode - 1 + step) % 4 + 1
        else:
            self.levels[index] = min(3, max(0, self.levels[index] + step))
            if not any(self.levels):
                self._massage_off()

    def _set_alarm(self, fields: bytes) -> None:
        enabled = fields != bytes(7)
        if enabled and (
            fields[1] not in {1, 2, 3, 5, 8} or fields[2] >= 24 or fields[3] >= 60
            or fields[4:] != b"\0\x01\0"
        ):
            raise ValueError("invalid MattressPoint alarm setting")
        self.alarm, self.alarm_enabled = fields[:4], enabled

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if name in _INACTIVE_PROBES and (
                error, detail
            ) == ("ServiceValidationError", "Start massage before changing its timer, level, or mode."):
                return "The plan turned massage off. The app gates timer, level and mode on active massage."
            return None
        if (name, error, detail) == ("memory_recall_1", "ValueError", "This memory slot is unavailable"):
            return "The Positions page has named presets and no numbered recall slots."
        if error != "ServiceValidationError":
            return None
        if name == "memory_program_1" and detail == "Contract Test Bed does not support program_memory.":
            return "The app saves named presets by holding their own buttons."
        if self.box == "BOX2442" and name in {"preset_anti_snore", "preset_lounge", "preset_tv"}:
            if detail == f"Contract Test Bed does not support {name.removeprefix('preset_')}.":
                return "BOX2442 has no TV/PC, Lounge or Anti-snore position buttons."
        return None


def build(route: Route) -> Recipe | None:
    box = route.variant
    chars = route.layout.get("services", {}).get(SERVICE, ())
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "mattresspoint" or box is None or box not in ("BOX2422", "BOX2442")
        or TX not in chars or RX not in chars
        or "write-without-response" not in props.get(TX, ()) or "notify" not in props.get(RX, ())
    ):
        return None

    active = wire_calls.steps(
        wire_calls.set_value("switch", "mattresspoint_massage", True),
        wire_calls.method("hold_control", "massage_timer", 1000),
        *(wire_calls.press(key) for key in _BUTTONS),
    )
    repeat = wire_calls.steps(
        wire_calls.method("disable_alarm"),
        wire_calls.method("configure_alarm", {"alarm": {
            "enabled": True, "hour": 6, "minute": 45, "weekdays": [0, 3],
            "wake_action": "massage", "reference_time": "local_start", "record_identity": None,
        }}),
    )
    return Recipe(MattressPoint(box), extra={
        "alarm:repeat_from_defaults": repeat,
        "massage:active_adjustments": active,
        "massage:after_timer_expiry": {
            **wire_calls.press("mattresspoint_query_massage"), "before": {"wait_ms": 1_800_000},
        },
    }, observe_after=dict.fromkeys(
        ("button:mattresspoint_disable_alarm", "set_alarm:memory_1", "set_alarm:massage",
         "alarm:repeat_from_defaults"),
        ("alarm_report",),
    ))
