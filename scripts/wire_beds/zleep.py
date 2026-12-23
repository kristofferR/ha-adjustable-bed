"""ZLEEP AI 1.4.0 (89), com.zleep.smart.ai, SLEEPONE AI and SE SLEEP: bed, air mattresses and pillows.

The frozen report fixes the handshake, the message formats, every writable
property with its range, and the spacing between writes. Reply texts, travel,
starting values, sleep readings and which edits report themselves are synthetic.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Collection
from typing import Any

from scripts.wire_calls import (
    Description,
    climate,
    method,
    press,
    set_value,
    steps,
)

from . import Notify, Recipe, Route

_ROLES = {
    "0000ffb1-0000-1000-8000-00805f9b34fb": "0000ff0a-0000-1000-8000-00805f9b34fb",
    "00010203-0405-0607-0809-0a0b0c0d0808": "00010203-0405-0607-0809-0a0b0c0d080a",
}
_FEC5 = "0000fec5-0000-1000-8000-00805f9b34fb"
_ADDRESS = "a1b2c3d4e5f6"
_CHALLENGE = "010203040506"
_ANSWER = "82a6b7c2d3e4f5"
_PROGRAMS = {
    "k1": "10220005", "a12": "10220001", "a8": "10220003", "a6": "10220004",
    "p1": "10220002", "p2": "10220006",
}
_ALARM = "02be071e01"
# Both later apps ask again for a report smaller than 1000 characters.
_PART = 400
type _Property = tuple[int, int]
BED_TYPES = ("zleep", "sleepone")


def night(bed: int, in_bed: int, score: int) -> str:
    """One stored report with all 53 keys the apps read. The values are synthetic."""
    minutes = 24
    curve = [in_bed, *[1200] * (minutes - 1)]
    report: dict[str, Any] = {
        "device_id": "synthetic", "type": bed, "bed": bed, "AlgorithmVersion": "1.0",
        "everFellAsleep": 1, "sleepQualityScore": score, "sleepLevel": "B",
        "arrayScoreAssigned": [20, 20, 20], "arrayScore": [18, 17, 19],
        "inbedTime": in_bed, "asleepTime": in_bed + 900, "awakeTime": in_bed + 27900,
        "outbedTime": in_bed + 28800, "sleepOnsetLatency": 900, "sleepDuration": 25200,
        "inbedDuration": 28800, "sleepEfficiency": 88, "soberDuration": 1800,
        "dreamDuration": 5400, "lightSleepDuration": 7200, "moderateSleepDuration": 7800,
        "deepSleepDuration": 4800, "soberPercent": 7, "dreamPercent": 20, "lightSleepPercent": 27,
        "moderateSleepPercent": 28, "deepSleepPercent": 18, "dreamLatency": 5400,
        "awake_in_sleep_number": 3, "awake_in_sleep_duration": 900,
        "sleepStage": [5, 3, 2, 1, 1, 2, 4, 3] * (minutes // 8), "outbedCounts": 1,
        "outbedEvents": [{"outTime": in_bed + 14400, "backTime": in_bed + 14700, "outDuration": 300}],
        "outbedDuration": 300, "outbedPercent": 1, "arrayHR": [58, 57, 56, 55] * (minutes // 4),
        "standardHR": 58, "avgHR": 57, "maxHR": 74, "minHR": 49, "SDNN": 42, "PNN50": 12,
        "fatigue": 35, "arrayBR": [15, 14, 14, 13] * (minutes // 4), "standardBR": 15,
        "avgBR": 14, "maxBR": 19, "minBR": 11, "arrayMov": [4, 0, 0, 2] * (minutes // 4),
        "movCounts": 36, "movFrequency": 5, "arrayBodyState": [1, 0] * (minutes // 2),
        "timeAxis": curve,
    }
    return json.dumps(report, separators=(",", ":"))


def _span(siid: int, first: int, last: int, low: int, high: int) -> dict[_Property, range]:
    return {(siid, piid): range(low, high + 1) for piid in range(first, last + 1)}


def _writable(model: str) -> tuple[dict[_Property, range], set[_Property], set[_Property]]:
    """Number ranges, on/off properties and alarm slots the app writes."""
    if model == "k1":
        numbers = {
            (2, 2): range(1, 19), (3, 2): range(481), (8, 4): range(-120, 141, 10),
            **_span(8, 1, 2, 1, 1), **_span(10, 1, 3, 0, 100), **_span(11, 1, 3, 0, 2),
        }
        for siid in (4, 5):
            numbers |= {(siid, 3): range(1, 31), (siid, 4): range(4), (siid, 5): range(30, 86)}
        return numbers, {(4, 1), (5, 1)}, {(12, slot) for slot in range(1, 6)}
    if model.startswith("p"):
        return (
            {**_span(4, 4, 6, 10, 60), (5, 1): range(5), (7, 9): range(101),
             (7, 4): range(-120, 141, 10)},
            {(5, 2), (7, 8)}, {(6, slot) for slot in range(1, 6)},
        )
    zones, sides = {"a12": (6, 2), "a8": (4, 2), "a6": (6, 1)}[model]
    numbers = {(9, 4): range(-120, 141, 10)}
    switches = {(9, 8)}
    for side in range(sides):
        numbers |= _span(5, 13 + 6 * side, 12 + 6 * side + zones, 10, 50)
        numbers |= {
            (6, 1 + 3 * side): range(4), (6, 2 + 3 * side): range(3),
            (6, 3 + 3 * side): range(zones), (7, 3 + side): range(51),
        }
        switches.add((6, 7 + side))
    return numbers, switches, {(8, slot) for slot in range(1, 1 + 5 * sides)}


def _initial(model: str) -> dict[_Property, Any]:
    state: dict[_Property, Any] = {(1, 2): "synthetic", (1, 4): "1.0.0", (2, 1): 0}
    if model == "k1":
        return state | {
            (2, 2): 0, (3, 1): False, (3, 2): 30, (8, 5): True, (8, 6): True,
            (4, 1): False, (4, 3): 10, (4, 4): 0, (4, 5): 50,
            (5, 1): False, (5, 3): 10, (5, 4): 1, (5, 5): 60,
            (6, 1): 62, (6, 2): 14, (7, 1): 0, (7, 2): 0,
            (10, 1): 20, (10, 2): 10, (10, 3): 5, (12, 1): _ALARM,
        }
    def sleeper(siid: int) -> dict[_Property, Any]:
        return {
            (siid, 1): True, (siid, 2): 5400, (siid, 4): 58, (siid, 5): 12, (siid, 6): 3,
            (siid, 7): 15, (siid, 8): 1,
        }
    if model.startswith("p"):
        return state | sleeper(3) | {
            (4, 1): 25, (4, 2): 30, (4, 3): 25, (4, 4): 25, (4, 5): 30, (4, 6): 25,
            (5, 1): 1, (5, 2): False, (7, 8): False, (7, 9): 40, (6, 1): "02be071e00",
        }
    state |= {(9, 8): False}
    for side in range(1 if model == "a6" else 2):
        state |= sleeper(3 + side)
        # Every mattress answers for six zones, although the A8 shows four.
        state |= {(5, 1 + 6 * side + zone): 30 + zone for zone in range(6)}
        state |= {(5, 13 + 6 * side + zone): 20 + zone for zone in range(6)}
        state |= {
            (6, 1 + 3 * side): 1, (6, 2 + 3 * side): -1, (6, 3 + 3 * side): -1,
            (6, 7 + side): False, (7, 1 + side): 24, (7, 3 + side): 0,
            (8, 1 + 5 * side): _ALARM,
        }
    return state


class Zleep:
    """One authenticated receiver that acknowledges each write."""

    # The hold still runs its time after the link drops.
    loss_deadline_ms = 1500
    # The clock messages may follow each other sooner than the rest.
    min_spacing = 200
    repeats_size = False

    def __init__(self, model: str, io: str) -> None:
        self.model, self.io = model, io
        numbers, self.switches, self.alarms = _writable(model)
        self.numbers: dict[_Property, Collection[int]] = {**numbers}
        self.clock = (9 if model.startswith("a") else 8 if model == "k1" else 7,
                      3 if model == "k1" else 2)
        self.state = _initial(model)
        self.reports_at = {"k": None, "a": (9, 1), "p": (7, 1)}[model[0]]
        # Two finished nights for every sleeper, the later one last.
        self.nights = {
            bed: [night(bed, 1_766_958_000 + 600 * bed, 71), night(bed, 1_767_044_400 + 600 * bed, 84)]
            for bed in range(2 if model in ("a12", "a8") else 1)
        }
        self.phase = "offline"
        self.last_write: int | None = None
        # The app waits before its hello, then spaces its messages.
        self.spacing = 500
        self.motion: dict[int, asyncio.TimerHandle] = {}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._halt()
            self.phase, self.last_write = "offline", None
        elif action == "subscribe" and uuid == self.io and self.phase == "offline":
            self.phase, self.last_write, self.spacing = "hello", now_ms, 500
        elif action == "before":
            if self.phase != "ready":
                raise ValueError("command before the handshake")
            if self.motion:
                raise ValueError("an axis still runs without its stop")
        elif action == "write" and uuid == self.io:
            assert self.last_write is not None
            if now_ms - self.last_write < self.spacing:
                raise ValueError("messages closer than the app sends them")
            self.last_write = now_ms
            if self.phase == "ready":
                self.spacing = self.min_spacing
                self._message(data, notify)
            else:
                self._authenticate(data, notify)
        else:
            raise ValueError(f"unexpected {action} on {uuid}")
        return b""

    def _authenticate(self, data: bytes, notify: Notify) -> None:
        if self.phase == "hello" and data.hex() == "80" + _ADDRESS:
            self.phase, self.spacing = "answer", 0
            notify(self.io, bytes.fromhex("81" + _CHALLENGE))
        elif self.phase == "answer" and data.hex() == _ANSWER:
            self.phase = "ready"
            notify(self.io, bytes.fromhex("8301"))
        else:
            raise ValueError("wrong handshake frame")

    def _send(self, notify: Notify, name: str, params: list[dict[str, Any]]) -> None:
        text = json.dumps(
            {"method": name, "clientToken": "", "params": params}, separators=(",", ":")
        ).encode() + b"\r\n"
        # Long replies arrive in pieces.
        for start in range(0, len(text), 120):
            notify(self.io, text[start : start + 120])

    def _message(self, data: bytes, notify: Notify) -> None:
        if not data.endswith(b"\r\n"):
            raise ValueError("message without its line end")
        message = json.loads(data)
        if json.dumps(message, separators=(",", ":")).encode() + b"\r\n" != data:
            raise ValueError("message is not compact")
        kind, params = message["method"], message["params"]
        if list(message)[:2] != ["method", "clientToken"] or message["clientToken"]:
            raise ValueError("wrong message envelope")
        if kind == "get_status":
            self._status(params, notify)
        elif kind == "action":
            allowed = {"k": (), "a": ((5, 1), (5, 2)), "p": ((4, 1),)}[self.model[0]]
            if (
                message["actionId"] != "dev_action"
                or list(params) != ["did", "siid", "aiid"]
                or params["did"]
                or (params["siid"], params["aiid"]) not in allowed
            ):
                raise ValueError("unknown action")
            self._send(notify, "action_reply", [{"siid": params["siid"], "code": 0}])
        elif kind == "control":
            (item,) = params
            if list(item) != ["did", "siid", "value", "piid"] or item["did"]:
                raise ValueError("wrong property write")
            self._control((item["siid"], item["piid"]), item["value"], notify)
        else:
            raise ValueError(f"unknown message {kind}")

    def _status(self, params: list[dict[str, str]], notify: Notify) -> None:
        if not 1 <= len(params) <= 4:
            raise ValueError("a main module reads at most four properties")
        reply = []
        for item in params:
            if list(item) != ["siid", "piid"] or not all(type(v) is str for v in item.values()):
                raise ValueError("wrong property read")
            key = int(item["siid"]), int(item["piid"])
            reply.append({
                "siid": key[0], "piid": key[1], "value": self.state.get(key, ""), "code": 0,
            })
        self._send(notify, "get_status_reply", reply)

    def _stored_night(self, key: _Property, value: Any, notify: Notify) -> None:
        """Answer a report request. Only the reads exist: a delete is an error."""
        request = json.loads(value)
        names = {
            "count": ["cmd", "bed"], "size": ["cmd", "bed", "rpt"],
            "data": ["cmd", "bed", "rpt", "offset"],
        }.get(request["cmd"])
        repeats = self.repeats_size and request.get("offset") == 0
        if names is None or list(request) != [*names, *(["size"] if repeats else [])]:
            raise ValueError(f"unexpected report request {value}")
        if json.dumps(request, separators=(",", ":")) != value:
            raise ValueError("report request is not compact")
        nights = self.nights[request["bed"]]
        if request["cmd"] == "count":
            reply = json.dumps({**request, "count": len(nights)}, separators=(",", ":"))
        else:
            if not 1 <= request["rpt"] <= len(nights):
                raise ValueError("report number outside the count")
            text = nights[request["rpt"] - 1]
            if repeats and request.pop("size") != len(text):
                raise ValueError("wrong report size")
            if request["cmd"] == "size":
                reply = json.dumps({**request, "size": len(text)}, separators=(",", ":"))
            else:
                part = text[request["offset"]:request["offset"] + _PART]
                # The apps cut the part out of the reply, where it is not escaped.
                reply = json.dumps(request, separators=(",", ":"))[:-1] + f',"data":"{part}"}}'
        self.spacing = 200
        self._send(notify, "properties_changed", [{"siid": key[0], "piid": key[1], "value": reply}])

    def _control(self, key: _Property, value: Any, notify: Notify) -> None:
        if key == self.reports_at:
            self._stored_night(key, value, notify)
            return
        if key == self.clock:
            valid = type(value) is int and value > 1_700_000_000
        elif key in self.switches:
            valid = type(value) is bool
        elif key in self.alarms:
            record = bytes.fromhex(value)
            valid = (
                len(record) == 5 and value == record.hex() and record[0] in (0, 2)
                and record[1] & 0x7F != 0 and record[2] < 24 and record[3] < 60
                and (record[1] & 0x80 != 0 or record[1].bit_count() == 1)
            )
        else:
            valid = type(value) is int and value in self.numbers.get(key, ())
        if not valid:
            raise ValueError(f"unexpected value {value!r} for {key}")
        self.state[key] = value
        siid, piid = key
        self._send(notify, "control_reply", [{"siid": siid, "piid": piid, "code": 0}])
        if key in {"a": ((6, 1), (6, 4)), "p": ((5, 1),)}.get(self.model[0], ()):
            self._report(notify, key)
        if self.model != "k1" or siid not in (2, 10, 11):
            return
        if siid == 11:
            self._move(piid, value, notify)
        elif siid == 2:
            # Synthetic presets: the axes arrive at once.
            back, legs = {4: (0, 0), 1: (30, 40)}.get(value, (45, 20))
            self.state |= {(10, 1): back, (10, 2): legs}
            self._report(notify, (2, 2), (10, 1), (10, 2))
        else:
            self._report(notify, key)

    def _report(self, notify: Notify, *keys: _Property) -> None:
        self._send(notify, "properties_changed", [
            {"siid": siid, "piid": piid, "value": self.state[siid, piid]} for siid, piid in keys
        ])

    def _move(self, motor: int, way: int, notify: Notify) -> None:
        axis = {1: 1, 2: 3, 3: 2}[motor]
        if timer := self.motion.pop(axis, None):
            timer.cancel()
        if not way:
            self._report(notify, (10, axis))
            return
        loop = asyncio.get_running_loop()

        def travel() -> None:
            # Synthetic four units each 400 ms.
            step = 4 if way == 1 else -4
            self.state[10, axis] = min(100, max(0, self.state[10, axis] + step))
            self._report(notify, (10, axis))
            self.motion[axis] = loop.call_later(0.4, travel)

        self.motion[axis] = loop.call_later(0.4, travel)

    def _halt(self) -> None:
        for timer in self.motion.values():
            timer.cancel()
        self.motion.clear()

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The next connection sends the stop this one could not."
        unsupported = ("Motor movement", "Flat", "Memory position", "Save memory")
        if (
            self.model != "k1"
            and not declared
            and error == "ServiceValidationError"
            and detail in {f"Contract Test Bed does not support {what}." for what in unsupported}
        ):
            return "This model has no motors or saved positions."
        return None


_SLEEPONE_PRESETS = (1, 2, 3, 4, 5, 6, 7, 10, 11, 14, 15, 17, 18)


class Sleepone(Zleep):
    """The same receiver as SLEEPONE AI 1.3.5 (57), com.sleepone.smart, and SE SLEEP
    1.3.4 (48), com.zhoujinyan.sleepone, use it.

    Their reports fix the property ranges, the 0.5 s after each write that a stop
    does not wait for, and the time sent twice in two passes. The apps send no
    handshake, so this receiver asks for none.
    """

    min_spacing = 500
    repeats_size = True

    def __init__(self, model: str, io: str) -> None:
        super().__init__(model, io)
        if model == "k1":
            self.numbers[2, 2] = _SLEEPONE_PRESETS
            self.switches.add((3, 1))
            self.state[1, 4] = "V1.0R14"
            return
        siid = 7 if model.startswith("p") else 9
        self.numbers |= _span(siid, 5, 7, 0, 100)
        self.state |= {(siid, 5): 10, (siid, 6): 20, (siid, 7): 30}
        if model.startswith("p"):
            self.state[6, 1] = "02be071e02"

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "write" and self.phase == "ready" and self._is_stop(data):
            self.last_write = now_ms - self.spacing
        result = super().respond(action, uuid, data, now_ms, notify)
        if action == "subscribe":
            self.phase, self.spacing = "ready", 0
        return result

    @staticmethod
    def _is_stop(data: bytes) -> bool:
        message = json.loads(data)
        if message["method"] != "control":
            return False
        (item,) = message["params"]
        return item["siid"] == 11 and item["value"] == 0


def _alarm(**kwargs: Any) -> Description:
    alarm = {"alarm": {
        "hour": 7, "minute": 30, "weekdays": [], "reference_time": "local_start",
        "record_identity": None, **kwargs,
    }}
    return steps(method("check_alarm", alarm), method("configure_alarm", alarm))


def _bed_actions() -> dict[str, Description]:
    return {
        "position:back": method("set_motor_position", "back", 35),
        "position:lumbar": method("set_motor_position", "lumbar", 15),
        "preset:sleep": press("zleep_preset_sleep"),
        "preset:leisure": press("zleep_preset_leisure"),
        "massage:legs": steps(
            set_value("select", "zleep_legs_massage_timer", "15 min"),
            set_value("number", "zleep_legs_massage_frequency", 4),
            set_value("number", "zleep_legs_massage_intensity", 85),
            set_value("switch", "zleep_legs_massage", True),
            set_value("switch", "zleep_legs_massage", False),
        ),
        "light:duration": set_value("number", "zleep_night_light_minutes", 480),
        "alarm:repeat": _alarm(
            enabled=True, slot=1, weekdays=[0, 1, 2, 3, 4], wake_action="zero_g"
        ),
        "alarm:once": _alarm(enabled=True, slot=5, wake_action="leisure"),
        "alarm:off": _alarm(enabled=False, slot=1),
        "fault:link_loss": method("hold_control", "back_up", 1000),
        "after_reconnect:legs_down": method("hold_control", "legs_down", 1000),
    }


def _mattress_actions(model: str) -> dict[str, Description]:
    sides = ("left",) if model == "a6" else ("left", "right")
    last = "hip" if model == "a8" else "feet"
    actions = {}
    for side in sides:
        actions |= {
            f"firmness:{side}": set_value("number", f"zleep_{side}_{last}_firmness", 45),
            f"mode:{side}:yoga": set_value("select", f"zleep_{side}_mode", "yoga_undulation"),
            f"mode:{side}:traction": set_value(
                "select", f"zleep_{side}_mode", f"traction_{last}"
            ),
            f"mode:{side}:ai": set_value("select", f"zleep_{side}_mode", "ai"),
            f"snore:{side}": set_value("switch", f"zleep_{side}_snore_intervention", True),
            f"heat:{side}": steps(
                climate(f"zleep_{side}_leg_heat", temperature=38),
                climate(f"zleep_{side}_leg_heat", power=False),
            ),
            f"save:{side}": method("save_target", side),
            f"alarm:{side}": _alarm(
                enabled=True, slot=2, weekdays=[6], wake_action="undulation", mattress_side=side
            ),
        }
    return actions | {
        "large_adjustments": set_value("switch", "zleep_large_adjustments", True),
        "alarm:off": _alarm(enabled=False, slot=1, mattress_side="left"),
    }


def _pillow_actions() -> dict[str, Description]:
    return {
        "height:neck": set_value("number", "zleep_pillow_neck_height", 60),
        "height:medium": method("set_height", "medium"),
        "mode:breath": set_value("select", "zleep_pillow_mode", "breath"),
        "snore": set_value("switch", "zleep_snore_intervention", True),
        "led": set_value("number", "zleep_led_brightness", 100),
        "large_adjustments": set_value("switch", "zleep_large_adjustments", True),
        "save": method("save_target"),
        "alarm:once": _alarm(enabled=True, slot=1),
        "alarm:off": _alarm(enabled=False, slot=1),
    }


def build(route: Route) -> Recipe | None:
    if route.variant not in _PROGRAMS:
        return None
    model = route.variant
    services = route.layout.get("services", {})
    io = next(
        char for service, char in reversed(_ROLES.items()) if char in services.get(service, ())
    )
    record = "0301" + "009bf1e5" + _ADDRESS + _PROGRAMS[model] + "0000000021" + "00"
    actions = (
        _bed_actions() if model == "k1"
        else _pillow_actions() if model.startswith("p")
        else _mattress_actions(model)
    )
    if route.bed_type == "sleepone" and model == "k1":
        actions |= {
            f"preset:{name}": press(f"zleep_preset_{name}")
            for name in ("get_up", "gaming", "sleep_aid", "yoga")
        }
    return Recipe(
        (Sleepone if route.bed_type == "sleepone" else Zleep)(model, io),
        connect=("async_on_connect", "async_after_connect", "async_refresh_diagnostics"),
        scanner={
            "backend": "service_info", "source": "AA:BB:CC:DD:EE:01", "connectable": True,
            "rssi": -50, "service_data": {_FEC5: record}, "advertisement_hex": None,
        },
        extra=actions,
        blocked_hold=model != "k1",
        # Drop the link while the back rises, before its stop.
        loss_after_ms=900 if model == "k1" else None,
    )
