"""Purple Powerbase 2.26 (1) for iPhone, com.purpleV2.Reverie, from its frozen report.

A 108 module takes checksummed frames on one characteristic and reports nine bytes, or
eight on the older module. A 110 module takes bare values, one characteristic per
function, and reports each on its own characteristic. Travel speed, preset positions,
memories and when a report arrives are illustrative: the report leaves them to the bed.
"""

from __future__ import annotations

import asyncio
from functools import reduce
from operator import xor
from typing import Any

from scripts.wire_calls import method, press

from . import Notify, Recipe, Route
from .reverie import not_offered

_DATA = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
_CHAR = "db80{}-f324-29c3-38d1-85c0c2e86885"
_FIRMWARE = "00001534-1212-efde-1523-785feabcd123"
_PRESETS = {"zero_g": [32, 71], "anti_snore": [12, 0], "flat": [0, 0]}


class _Motors:
    """Positions that move while a motor runs, reported every 200 ms."""

    loss_deadline_ms = 7  # The link drops during the first write.

    def __init__(self) -> None:
        self.levels = [28, 19, 40]
        self.goals: list[int | None] = [None, None, None]
        self.massage = [0, 0]
        self.memory = {slot: [8 * slot, 4 * slot] for slot in range(1, 5)}
        self.timer: asyncio.TimerHandle | None = None

    def run(self, axis: int, goal: int, notify: Notify) -> None:
        self.goals[axis] = goal
        if self.timer is None:
            self._later(notify)

    def _later(self, notify: Notify) -> None:
        def tick() -> None:
            self.timer = None
            for axis, goal in enumerate(self.goals):
                if goal is None:
                    continue
                level = self.levels[axis]
                self.levels[axis] = level + max(-4, min(4, goal - level))
                if self.levels[axis] == goal:
                    self.goals[axis] = None
                self.report(axis, notify)
            if any(goal is not None for goal in self.goals):
                self._later(notify)

        self.timer = asyncio.get_running_loop().call_later(0.2, tick)

    def stop(self) -> None:
        self.goals = [None, None, None]
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def go(self, targets: list[int], notify: Notify) -> None:
        self.stop()
        for axis, target in enumerate(targets):
            self.run(axis, target, notify)

    def report(self, axis: int, notify: Notify) -> None:
        raise NotImplementedError

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and name == "fault:link_loss" and error == "ConnectionError":
            return "The link dropped as the movement started."
        if not declared and error == "ValueError":
            if detail == "This bed's light only turns on and off":
                return "The app has a light switch, no color."
            return not_offered(detail)
        return None


class _Module108(_Motors):
    _ALARM = ((1, 1), (1, 0), (2, 1), (2, 0))

    def __init__(self, old: bool) -> None:
        super().__init__()
        self.old = old
        self.alarm: list[bytes] = []
        self.reports = 0

    def report(self, axis: int, notify: Notify) -> None:
        # The older module sends both lengths, so its scenario alternates them.
        self.reports += 1
        body = bytes((0, *self.levels[:2], *self.massage, 0, 0, 0))
        notify(_DATA, body if self.old and self.reports % 2 else b"\x55" + body)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.alarm:
                raise ValueError("a 108 alarm needs all four frames")
            return b""
        if action == "disconnect":
            self.stop()
            return b""
        if uuid != _DATA:
            raise ValueError("the 108 module has one characteristic")
        if action == "subscribe":
            self.report(0, notify)
        if action != "write":
            return b""
        if data[0] != 0x55 or reduce(xor, data):
            raise ValueError(f"bad 108 frame {data.hex()}")
        op, body = data[1], data[2:-1]
        if op == 0x80:
            self._alarm_frame(data)
            return b""
        if self.alarm:
            raise ValueError("a command inside a 108 alarm")
        if len(body) != (op in (0x51, 0x52, 0x53, 0x54)):
            raise ValueError(f"108 command {op:02x} with the wrong length")
        if op in (1, 2, 3, 4):
            self.run((op - 1) % 2, 100 if op < 3 else 0, notify)
        elif op == 0xFF:
            self.stop()
        elif op in (0x05, 0x15, 0x16):
            self.go(_PRESETS[{0x05: "flat", 0x15: "zero_g", 0x16: "anti_snore"}[op]], notify)
        elif op in range(0x11, 0x15):
            self.go(self.memory[op - 0x10], notify)
        elif op in range(0x21, 0x25):
            self.memory[op - 0x20] = self.levels[:2]
        elif op in (0x51, 0x52) and body[0] <= 100:
            self.run(op - 0x51, body[0], notify)
        elif op in (0x53, 0x54) and body[0] <= 10:
            self.massage[op - 0x53] = body[0]
        elif op == 0x35:
            self.massage = [0, 0]
        elif op not in (0x41, 0x42, 0x43, 0x44, 0x5B):
            raise ValueError(f"no control of the app sends {data.hex()}")
        self.report(0, notify)
        return b""

    def _alarm_frame(self, data: bytes) -> None:
        if self.old:
            raise ValueError("the app stores no alarm on the older module")
        group, zone, value, hours, minutes, _seconds, last = data[3:10]
        if len(data) != 11 or data[2] != 1 or last or (group, zone) != self._ALARM[len(self.alarm)]:
            raise ValueError(f"108 alarm frame out of order: {data.hex()}")
        if value > (100 if group == 1 else 10) or hours > 23 or minutes > 59:
            raise ValueError(f"108 alarm value: {data.hex()}")
        self.alarm = [*self.alarm, data] if len(self.alarm) < 3 else []


class _Module110(_Motors):
    _POSITIONS = ("1041", "1042", "1040")
    _MOTION = ("1021", "1022", "1020")

    def __init__(self, step: int, firmware: bytes, tilt: bool) -> None:
        super().__init__()
        self.step = step
        self.firmware = firmware
        self.tilt = tilt
        self.light = 40
        self.wave = 0
        self.stored: dict[int, bytes] = {}
        self.armed: dict[int, bytes] = {}
        self.pending: int | None = None

    def report(self, axis: int, notify: Notify) -> None:
        notify(_CHAR.format(self._POSITIONS[axis]), bytes([self.levels[axis]]))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.pending is not None:
                raise ValueError("a stored 110 alarm was never armed")
            return b""
        if action == "disconnect":
            self.stop()
            return b""
        if uuid == _FIRMWARE:
            if action != "read":
                raise ValueError("the app only reads the firmware version")
            return self.firmware
        number = uuid[4:8].upper()
        if uuid != _CHAR.format(number.lower()):
            raise ValueError(f"unknown 110 characteristic {uuid}")
        if action in ("read", "subscribe"):
            return self._value(number) if action == "read" else b""
        if action != "write":
            return b""
        self._write(number, data, notify)
        return b""

    def _value(self, number: str) -> bytes:
        if number in self._POSITIONS:
            return bytes([self.levels[self._POSITIONS.index(number)]])
        return bytes([{
            "1061": self.massage[0], "1060": self.massage[1], "1080": self.wave,
            "10A0": self.light, "10B0": 1,
        }[number]])

    def _write(self, number: str, data: bytes, notify: Notify) -> None:
        if number in self._MOTION and data in (b"\0", b"\x01", b"\x02"):
            axis = self._MOTION.index(number)
            if data[0]:
                self.run(axis, 100 if data[0] == 1 else 0, notify)
            else:
                self.goals[axis] = None
                self.report(axis, notify)
        elif number in self._POSITIONS and len(data) == 1 and data[0] <= 100:
            self.run(self._POSITIONS.index(number), data[0], notify)
        elif number in ("1061", "1060") and len(data) == 1:
            if data[0] % self.step or data[0] > 10 * self.step:
                raise ValueError(f"110 massage value {data[0]} is no level of this module")
            self.massage[number == "1060"] = data[0]
            notify(_CHAR.format(number), data)
        elif number == "1080" and data in (b"\x01", b"\x02", b"\x03", b"\x04"):
            self.wave = data[0]
        elif number == "10A0" and data in (b"\0", b"\x64"):
            self.light = data[0]
            notify(_CHAR.format("10a0"), data)
        elif number == "10D0" and len(data) == 1:
            self._preset(data[0], notify)
        elif number == "10D0" and len(data) == 10:
            self._setting(data, notify)
        elif number == "10C0":
            self._alarm(data)
        else:
            raise ValueError(f"no control of the app writes {data.hex()} to {number}")

    def _preset(self, code: int, notify: Notify) -> None:
        if code in (1, 2, 3):
            if self.tilt:
                raise ValueError("a Tilt base gets positions, not preset commands")
            self.go(_PRESETS[("zero_g", "anti_snore", "flat")[code - 1]], notify)
        elif code in range(4, 8):
            self.go(self.memory[code - 3], notify)
        elif code in range(0x84, 0x88):
            self.memory[code - 0x83] = self.levels[:2]
        else:
            raise ValueError(f"unknown 110 preset {code:02x}")

    def _setting(self, data: bytes, notify: Notify) -> None:
        slot, *positions, head, foot = data[:6]
        if max(positions) > 100 or max(head, foot) > 10 * self.step or data[9]:
            raise ValueError(f"110 setting out of range: {data.hex()}")
        if slot == 0:
            if self.firmware == b"\x00\x01":
                raise ValueError("firmware 1.0 gets each part on its own")
            if any(data[6:9]):
                raise ValueError("a setting to run now carries no time")
            self.massage = [head, foot]
            self.go(positions, notify)
        elif slot >= 0x8C:
            self.pending = slot - 0x80
            self.stored[self.pending] = data[6:9]
        else:
            raise ValueError(f"the app stores alarms from slot 12: {data.hex()}")

    def _alarm(self, data: bytes) -> None:
        if data == b"\x02":
            self.stored.clear()
            self.armed.clear()
        elif len(data) == 8 and data[:2] == b"\x01\x03" and not data[3] and not data[7]:
            if data[2] != self.pending or self.stored[data[2]] != data[4:7]:
                raise ValueError("a 110 alarm is armed for the slot and time just stored")
            self.armed[data[2]], self.pending = data[4:7], None
        else:
            raise ValueError(f"unknown 110 alarm command {data.hex()}")


def _alarm(hour: int, **fields: Any) -> dict[str, Any]:
    return method("configure_alarm", {"alarm": {
        "enabled": True, "hour": hour, "minute": 15, "weekdays": [],
        "reference_time": "local_start", "record_identity": None,
        "head_position": 40, "foot_position": 30, "head_massage_level": 3,
        "foot_massage_level": 2, **fields,
    }})


def _comfort(**fields: int) -> dict[str, Any]:
    return {"service": "purple_powerbase.comfort", "data": {
        "head_position": 60, "foot_position": 30, "head_massage": 3, "foot_massage": 2, **fields,
    }}


def build(route: Route) -> Recipe | None:
    options = route.receiver_options
    if "module" not in options:
        return None
    base = route.variant
    extra: dict[str, dict[str, Any]] = {}
    if options["module"] == "108":
        bed: _Module108 | _Module110 = _Module108(options.get("old", False))
        third = {}
    else:
        bed = _Module110(
            options["step"], bytes.fromhex(options.get("firmware", "0301")), base == "R650"
        )
        third = {"lumbar_position": 20} if base in ("Other", "7HT", "R650") else {}
    if base != "3E":
        extra["comfort"] = _comfort(**third)
        extra["comfort:again"] = {
            **_comfort(**{**third, "head_position": 10}), "before": {"wait_ms": 45000},
        }
        extra["comfort:stopped"] = {**method("stop_all"), "before": {"wait_ms": 3000}}
        if not options.get("old"):
            extra["set_alarm:1"] = _alarm(6, **third)
        if options["module"] == "110":
            extra["set_alarm:2"] = _alarm(7, slot=2, head_massage_level=0)
            extra["set_alarm:off"] = method("configure_alarm", {"alarm": {
                "enabled": False, "weekdays": [], "reference_time": "local_start",
                "record_identity": None,
            }})
    extra["fault:link_loss"] = method("move_back_up")
    extra["after_reconnect:stop"] = method("move_back_stop")
    extra["after_reconnect:light"] = press("purple_powerbase_identify")
    return Recipe(
        bed, startup=("settle_notifications",), renew=(1200, 800), extra=extra, loss_after_ms=3,
    )
