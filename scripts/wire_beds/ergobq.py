"""ErgoBQ 1.8.1 and 1.9, com.bestqi.ergobqandroid, electric BED P1.

The corrected Android report (R1-R4) and December DP41, metadata and lifecycle
addenda establish framing, control maps, session order and parsers. See the
P1 examples in tests/fixtures/ergobq. There is no proven RTC or feature ACK.
The default MTU fits the exercised frames. The mattress and account flows are
outside this route.

Stamp matching, starting values, persistence, travel, and which accepted edits
produce immediate CMD05 reports are synthetic. The receiver treats a target
whose caller finishes at delivery as a one-shot number edit. A held gesture
uses identical target bytes, with elapsed travel until DP5 or loss of link.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from scripts.wire_calls import Description, cover, method, press, set_value, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_PRODUCT_AXES = {
    "txbazdssmqcnndfc": (1, 2, 3, 4),
    "txbazdssmqcnndfd": (1, 2, 3),
    "txbazdssmqcnndfe": (1, 2, 4),
    "txbazdssmqcnndff": (1, 2),
}
_PROGRAM = bytes.fromhex("210100018101a10201ff")
_FIXED_PROGRAM = bytes.fromhex("3102003c0700030218251309aabb02a4122d5a112233012c00050000")
_DELETED_PROGRAM = bytes.fromhex("0b0100050000")
_LIMITS = {1: 65, 2: 45, 3: 35, 4: 145, 51: 100, 53: 120}
_ENUMS = {6: 7, 7: 7, 8: 7, 9: 2, 10: 1, 32: 2}
_SWITCHES = {5, 18, 30, 50}
_STOP = b"\x05\x01\x00\x01\x01"


def _frame(command: int, payload: bytes = b"") -> bytes:
    raw = b"\x55\xaa\x00" + bytes([command]) + len(payload).to_bytes(2) + payload
    crc = 0xFFFF
    for byte in raw:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 * (crc & 1))
    return raw + crc.to_bytes(2)


def _field(dp: int, value: bytes) -> bytes:
    kind = 0
    if dp in _SWITCHES:
        kind = 1
    elif dp in _LIMITS or dp in (16, 17):
        kind = 2
    elif dp in _ENUMS:
        kind = 4
    return bytes([dp, kind]) + len(value).to_bytes(2) + value


def _massage(value: bytes) -> bool:
    return len(value) == 4 and value[0] <= 1 and value[1] <= 5 and value[2] <= 3 and value[3] <= 60


def _schedule(record: bytes) -> bool:
    if len(record) < 7:
        return False
    task, status, repeat, hour, minute, kind = record[:6]
    if not 1 <= task <= 5 or status > 2 or repeat & 1 or hour > 23 or minute > 59:
        return False
    if kind == 1:
        return (len(record) == 7 and 11 <= record[6] <= 30) or record[6:] in (
            _PROGRAM, _FIXED_PROGRAM, _DELETED_PROGRAM,
        )
    return (
        kind == 0
        and len(record) == 24
        and record[6] <= 1
        and (record[7] <= 7 or record[7] == 255)
        and record[8] <= 1
        and record[9] <= 1
        and _massage(record[10:14])
        and _massage(record[14:18])
        and (not record[9] or record[10:14] == record[14:18])
        and record[18] <= 1
        and record[19] <= 100
        and record[23] <= 120
    )


def _valid(dp: int, value: bytes) -> bool:
    if dp in _SWITCHES:
        return value in (b"\x00", b"\x01") and (dp != 5 or value == b"\x01")
    if dp in _LIMITS:
        return len(value) == 4 and int.from_bytes(value) <= _LIMITS[dp]
    if dp in _ENUMS and dp != 32:
        return len(value) == 1 and value[0] <= _ENUMS[dp]
    if dp in (12, 14):
        return _massage(value)
    if dp == 41:
        return _schedule(value)
    if dp == 52:
        return len(value) == 3
    if dp == 60:
        return value in (_PROGRAM, _FIXED_PROGRAM)
    if dp == 61:
        return len(value) == 4 and value[1:] == bytes(3)
    return False


def _controls(payload: bytes) -> dict[int, bytes]:
    fields: dict[int, bytes] = {}
    while payload:
        if len(payload) < 4:
            raise ValueError("Truncated ErgoBQ control")
        dp, size = payload[0], int.from_bytes(payload[2:4])
        value = payload[4 : 4 + size]
        if dp in fields or payload[: 4 + size] != _field(dp, value) or not _valid(dp, value):
            raise ValueError(f"Invalid ErgoBQ DP{dp}")
        fields[dp] = value
        payload = payload[4 + size :]
    # Native map iteration does not guarantee TLV order.
    if fields.keys() == {60, 61}:
        return fields
    if 60 in fields or (61 in fields and fields[61][0] not in (3, *range(11, 31))):
        raise ValueError("Invalid ErgoBQ DIY control map")
    if len(fields) == 1 and 10 not in fields:
        return fields
    if fields.keys() == {9, 10} and fields[9] == bytes([2]):
        return fields
    if fields.keys() == {12, 14} and fields[12] == fields[14]:
        return fields
    raise ValueError("Invalid ErgoBQ control map")


@dataclass(frozen=True)
class _Motion:
    axis: int
    start_ms: int
    origin: int
    target: int

    def position(self, elapsed_ms: int) -> bytes:
        # Synthetic ten units per second. Units and travel limits vary by axis.
        delta = self.target - self.origin
        travel = min(abs(delta), elapsed_ms // 100)
        return (self.origin + (travel if delta > 0 else -travel)).to_bytes(4)


class ErgoBQ:
    def __init__(self, product: str, axes: tuple[int, ...], stamp: str, *, current: bool) -> None:
        self.product = product.encode()
        self.stamp = stamp.encode()
        self.phase = "offline"
        self.motion: _Motion | None = None
        self.samples: list[asyncio.TimerHandle] = []
        self.current = current
        self.state = {axis: (15).to_bytes(4) for axis in axes}
        self.state.update(
            {
                9: b"\x00",
                12: bytes(4),
                14: bytes(4),
                18: b"\x00",
                30: b"\x00",
                31: bytes(4),
                32: b"\x01",
                33: bytes(6),
                54: bytes.fromhex("0132ff001005"),
            }
        )
        if current:
            self.state.update({16: (65).to_bytes(4), 17: (80).to_bytes(4)})
        self.schedules: dict[int, bytes] = {}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._finish(now_ms)
            self.phase = "offline"
        elif action == "subscribe" and uuid == _RX and self.phase == "offline":
            self.phase = "auth"
        elif action == "before":
            if self.phase != "ready":
                raise ValueError("Incomplete ErgoBQ startup")
            if move := self.motion:
                if now_ms != move.start_ms:
                    raise ValueError("ErgoBQ gesture ended without DP5 STOP")
                self._finish(now_ms, absolute=True)
        elif action == "write" and uuid == _TX:
            if not 8 <= len(data) <= 520 or _frame(data[3], data[6:-2]) != data:
                raise ValueError("Invalid ErgoBQ frame or CRC")
            command, payload = data[3], data[6:-2]
            if self.motion and (command != 4 or payload != _STOP):
                raise ValueError("ErgoBQ command before DP5 STOP")
            self._request(command, payload, now_ms, notify)
        else:
            raise ValueError(f"Unexpected ErgoBQ {action} on {uuid}")
        return b""

    def _request(self, command: int, payload: bytes, now_ms: int, notify: Notify) -> None:
        if self.phase == "auth" and command == 3 and payload.startswith(b"\x01\x01"):
            accepted = payload[2:] == self.stamp
            self.phase = "clock" if accepted else "closed"
            notify(_RX, _frame(3, bytes([accepted])))
        elif self.phase in ("clock", "ready") and command == 12:
            if len(payload) != 6 or payload[4] > 1 or (payload[5] % 2 and payload[5] != 255):
                raise ValueError("Invalid ErgoBQ RTC")
            if self.phase == "clock":
                self.phase = "features"
        elif self.phase in ("features", "ready") and command == 0 and not payload:
            if self.phase == "features":
                self.phase = "state"
        elif self.phase in ("state", "ready") and command == 2 and not payload:
            self.phase = "ready"
            notify(_RX, _frame(5, b"".join(_field(dp, v) for dp, v in self.state.items())))
        elif self.phase != "ready":
            raise ValueError(f"Expected ErgoBQ {self.phase}")
        elif command == 1 and payload == b"\x00":
            notify(_RX, _frame(1, b"\x01\x01\x10" + self.product + b"\x02\x02H1\x03\x04V2.3"))
        elif command == 3 and payload == b"\x00\x02" + self.stamp:
            self.phase = "closed"
            notify(_RX, _frame(3, b"\x01"))
        elif command == 4:
            self._apply(_controls(payload), now_ms, notify)
        else:
            raise ValueError("Unknown ErgoBQ request")

    def _apply(self, fields: dict[int, bytes], now_ms: int, notify: Notify) -> None:
        if 12 in fields and 14 in fields and self.state[18] != b"\x01":
            raise ValueError("Unsynchronized ErgoBQ massage")
        reports = b""
        for dp, value in fields.items():
            if dp <= 4:
                if dp not in self.state:
                    raise ValueError("Motor absent from ErgoBQ layout")
                self._start(dp, int.from_bytes(value), now_ms, notify)
            elif dp == 5:
                reports += self._finish(now_ms)
            elif dp in (6, 7, 8, 10):
                # Scene actions and force-sync direction have no established ACK.
                continue
            elif dp == 9 and self.current:
                self.state[9] = value
                reports += _field(9, value) + b"".join(
                    _field(axis, self.state[axis]) for axis in self.state if axis <= 4
                )
            elif dp == 41:
                task, status = value[:2]
                # Leave the disabled saved-mode edit pending during the
                # current profile's later delete refresh.
                defer_edit_report = self.current and status == 1 and len(value) == 7
                if status:
                    self.schedules[task] = value
                else:
                    previous = self.schedules.pop(task, None)
                    if self.current and previous is not None and task == 1:
                        # Deliver an older save reply on either side of the delete refresh.
                        echo = _frame(5, _field(41, previous))
                        loop = asyncio.get_running_loop()
                        loop.call_later(0.25, notify, _RX, echo)
                        loop.call_later(1.25, notify, _RX, echo)
                    value = value[:6]
                if self.schedules:
                    self.state[41] = b"".join(self.schedules.values())
                else:
                    self.state.pop(41, None)
                if (status and not defer_edit_report) or not self.current or (not status and task == 3):
                    reports += _field(dp, value)
            elif 50 <= dp <= 53:
                packed = bytearray(self.state[54])
                start, end = ((0, 1), (1, 2), (2, 5), (5, 6))[dp - 50]
                packed[start:end] = value if dp == 52 else value[-1:]
                self.state[54] = bytes(packed)
                reports += _field(dp, value)
            else:
                if dp == 61 and value[0] != 3:
                    value = value[:2] + (2 if value[0] == 49 else 300).to_bytes(2)
                self.state[dp] = value
                reports += _field(dp, value)
        if reports:
            notify(_RX, _frame(5, reports))

    def _start(self, axis: int, target: int, now_ms: int, notify: Notify) -> None:
        move = self.motion = _Motion(axis, now_ms, int.from_bytes(self.state[axis]), target)
        loop = asyncio.get_running_loop()
        for elapsed in range(250, 2000, 500):
            report = _frame(5, self._position_report(axis, move.position(elapsed)))
            self.samples.append(loop.call_later(elapsed / 1000, notify, _RX, report))

    def _finish(self, now_ms: int, *, absolute: bool = False) -> bytes:
        if not (move := self.motion):
            return b""
        for timer in self.samples:
            timer.cancel()
        self.samples.clear()
        self.motion = None
        position = move.target.to_bytes(4) if absolute else move.position(now_ms - move.start_ms)
        self.state[move.axis] = position
        return self._position_report(move.axis, position)

    def _position_report(self, axis: int, position: bytes) -> bytes:
        route = _field(9, self.state[9]) if self.current else b""
        return route + _field(axis, position)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def _actions(*, current: bool) -> dict[str, Description]:
    custom = {
        "task": 1,
        "status": 2,
        "repeat": 0,
        "hour": 7,
        "minute": 30,
        "light": {"on": False, "brightness": 50, "red": 255, "green": 0, "blue": 16, "minutes": 5},
    }
    actions = {}
    if current:
        actions.update({
            "target:head_10": set_value("number", "ergobq_target_1", 10),
            "cover:head_after_number": cover("head", "close"),
        })
    actions.update({
        "target:head_15": method("target", 1, 15),
        "light:rgb": method("set_light_color", {"tuple": [255, 0, 16]}),
        "massage:both": steps(
            method("set_massage_sync", True),
            method("change_massage", "head", "on", True),
            method("set_massage_sync", False),
        ),
        "massage:head": steps(
            method("change_massage", "head", "mode", 0),
            method("change_massage", "head", "intensity", 3),
            method("change_massage", "head", "minutes", 15),
        ),
        "schedule:custom": {"service": "ergobq.custom_schedule", "data": custom},
        "schedule:saved_mode": {
            "service": "ergobq.diy_schedule",
            "data": {"task": 2, "status": 1, "repeat": 2, "hour": 6, "minute": 45, "mode": 11},
        },
        "schedule:read": press("ergobq_refresh"),
        "schedule:delete": {"service": "ergobq.custom_schedule", "data": {**custom, "status": 0}},
    })
    if current:
        actions["schedule:recreate"] = {
            "before": {"wait_ms": 1100},
            "service": "ergobq.custom_schedule",
            "data": {**custom, "hour": 11},
        }
    actions.update({
        "program:run": {"service": "ergobq.run_diy", "data": {"mode": 11}},
        "program:stop": press("ergobq_diy_stop"),
        "fault:link_loss": method("hold_control", "1_up", 1000),
        "after_reconnect:head_down": method("hold_control", "1_down", 1000),
    })
    if current:
        actions["side:b_tap"] = steps(
            set_value("select", "ergobq_side", "b"), cover("head", "open"),
        )
        actions["program:upload"] = {
            "service": "ergobq.run_diy", "data": {"mode": 33, "program_hex": _PROGRAM.hex()},
        }
        actions["schedule:program"] = {
            "service": "ergobq.diy_schedule",
            "data": {"task": 3, "status": 2, "repeat": 0, "hour": 8, "minute": 0,
                     "mode": 11, "program_hex": _PROGRAM.hex()},
        }
        actions["schedule:timed"] = {
            "service": "ergobq.schedule",
            "data": {
                "kind": "custom", "task": 3, "status": 2, "hour": 21, "minute": 37,
                "weekdays": ["sunday", "wednesday", "saturday"],
                "position": True, "scene": "reading", "massage": True, "sync_massage": False,
                "head": {"on": True, "intensity": 3, "mode": "pulse", "minutes": 29},
                "legs": {"on": True, "intensity": 1, "mode": "intermittent", "minutes": 57},
                "light": {"on": True, "brightness": 73, "red": 18, "green": 126, "blue": 228, "minutes": 42},
            },
        }
        actions["schedule:reuse"] = {
            "service": "ergobq.schedule", "data": {"kind": "reported", "task": 3, "status": 2},
        }
        actions["schedule:select_saved"] = {
            "service": "ergobq.schedule",
            "data": {
                "kind": "diy", "task": 3, "status": 2, "hour": 21, "minute": 37,
                "weekdays": ["sunday", "wednesday", "saturday"], "mode": 11, "mode_type": 1,
            },
        }
        actions["schedule:delete_program"] = {
            "service": "ergobq.schedule",
            "data": {
                "kind": "reported", "task": 3, "status": 0, "confirmed": True,
                "refreshed_catalog": [{"mode": 11, "mode_type": None, "program_hex": _DELETED_PROGRAM.hex()}],
            },
        }
        fixed = {"service": "ergobq.run_diy", "data": {"mode": 49, "program_hex": _FIXED_PROGRAM.hex()}}
        actions["program:fixed"] = fixed
        actions["program:after_expiry"] = {"before": {"wait_ms": 2050}, **fixed}
        actions["program:reselect"] = fixed
    return actions


def build(route: Route) -> Recipe | None:
    props = route.layout.get("properties", {})
    product = route.entry_data.get("product_type")
    current = route.variant == "v1_9"
    if (
        route.bed_type != "ergobq"
        or route.variant not in (None, "auto", "v1_9")
        or product not in (_PRODUCT_AXES if current else ("txbazdssmqcnndfc", "txbazdssmqcnndfd"))
        or not {_TX, _RX} <= set(route.layout.get("services", {}).get(_SERVICE, ()))
        or not {"write", "write-without-response"}.intersection(
            props.get(_TX, props.get("*", ("write",)))
        )
        or "notify" not in props.get(_RX, props.get("*", ("notify",)))
    ):
        return None
    serial = route.entry_data.get("ergobq_serial", "")
    if not isinstance(serial, str):
        return None
    try:
        raw = bytes.fromhex(serial)
    except ValueError:
        return None
    if raw and len(raw) != 6:
        return None
    axes = _PRODUCT_AXES[product] if current else (1, 2, 3, 4) if raw and raw[4] == 4 else (1, 2)
    extra = _actions(current=current)
    # The phase-2 reference request uses an empty stamp.
    if route.entry_data.get("ergobq_stamp", "") == "":
        extra["association:unlink"] = method("unlink", 2)
    return Recipe(
        ErgoBQ(product, axes, route.receiver_options.get("expected_stamp", ""), current=current),
        lease_control="1_down",
        renew=(1200, 800),
        extra=extra,
        observe_after={"program:fixed": ("program",)} if current else {},
        loss_after_ms=355,
    )
