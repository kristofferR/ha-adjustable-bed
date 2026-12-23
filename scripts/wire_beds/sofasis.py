"""Sofasis Home 1.1.5 and Sofasis Home Bluetooth 1.1.4: a main unit with additional units.

Every frame, reply field and rule comes from the two apps' frozen reports. Travel
times, addresses and the information record are synthetic: the apps never read a
position. The model refuses what neither app does here, above all changing which
units the main unit has.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass

from scripts.wire_calls import cover, method, timed_move

from . import Notify, Recipe, Route

BED_TYPES = ("sofasis_home",)
_TAIL = "-9b2c-4d6e-8f01-2c7a9e5b1d00"
COMMAND, UNITS, STATUS, INFO = (f"a5f1000{n}{_TAIL}" for n in range(1, 5))
MAIN, SECOND, THIRD = (f"AA:BB:CC:DD:EE:0{n}" for n in range(1, 4))
_OTHER_END = {"FWD": "REV", "REV": "FWD"}


@dataclass
class Motor:
    """One unit. It runs from one end (0) to the other (1) in ``travel_ms``."""

    mac: str
    senses: bool = True
    online: bool = True
    travel_ms: int = 6000
    position: float = 0.0
    direction: str | None = None
    started: int = 0
    timer: asyncio.TimerHandle | None = None

    def left_ms(self, direction: str) -> int:
        return round((1 - self.position if direction == "FWD" else self.position) * self.travel_ms)

    def end(self) -> str | None:
        return {0.0: "REV", 1.0: "FWD"}.get(self.position) if self.senses else None

    def settle(self, now_ms: int) -> int:
        """Stop, and return how long it ran."""
        ran = now_ms - self.started
        step = ran / self.travel_ms * (1 if self.direction == "FWD" else -1)
        self.position = min(1.0, max(0.0, round(self.position + step, 4)))
        self.direction = None
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        return ran


class Furniture:
    """The main unit's side of the link."""

    loss_deadline_ms = 450
    loss_write_count = 1

    def __init__(self, *motors: Motor, reports_ends: bool = True) -> None:
        self.motors = {motor.mac: motor for motor in motors}
        # The older app knows no current sensing, ends, stop reasons or information record.
        self.reports_ends = reports_ends
        self.subscribed: set[str] = set()
        self.number = 0
        self.busy: str | None = None
        self.fault: str | None = None
        self.lost_run = False
        # What a motor does when the link drops is not in the apps.
        self.runs_without_link = False
        self.frames: list[str] = []

    def rows(self) -> bytes:
        rows = []
        for mac, motor in self.motors.items():
            role, code = ("MASTER", "G") if mac == MAIN else ("NODE", "N")
            row: dict[str, object] = {
                "mac": mac, "code": f"{code}-{mac[-5:].replace(':', '')}", "name": f"Sofasis-{code}-{mac}",
                "role": role, "online": motor.online, "relay": motor.direction or "IDLE", "led": False,
            }
            if self.reports_ends:
                row["cs"] = motor.senses
                if motor.direction is None and motor.end():
                    row["end"] = motor.end()
            rows.append(row)
        return json.dumps({"devices": rows}, separators=(",", ":")).encode()

    def event(self, notify: Notify, name: str, mac: str, **fields: object) -> None:
        if STATUS in self.subscribed:
            record = {"ev": name, "mac": mac, **{k: v for k, v in fields.items() if v is not None}}
            notify(STATUS, json.dumps(record, separators=(",", ":")).encode())

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if any(motor.direction for motor in self.motors.values()):
                raise ValueError("a motor was left running")
        elif action == "disconnect":
            self.lost_run = any(motor.direction for motor in self.motors.values())
            if not self.runs_without_link:
                for motor in self.motors.values():
                    motor.settle(now_ms)
            self.subscribed.clear()
            self.number = 0  # An app that starts again counts from one.
        elif action == "subscribe" and uuid in (UNITS, STATUS):
            self.subscribed.add(uuid)
        elif action == "read" and uuid == INFO and self.reports_ends:
            return json.dumps({"fw": "1.2.0", "build": 34, "mac": MAIN}, separators=(",", ":")).encode()
        elif action == "write" and uuid == COMMAND and self.subscribed == {UNITS, STATUS}:
            self.write(data, now_ms, notify)
        elif action != "unsubscribe":
            raise ValueError(f"unexpected Sofasis {action} on {uuid}")
        return b""

    def write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        frame = json.loads(data)
        if json.dumps(frame, separators=(",", ":")).encode() != data:
            raise ValueError("the apps send compact JSON")
        # A write that failed is repeated with its own number, and one that never left uses it up.
        if type(frame["id"]) is not int or frame["id"] < self.number:
            raise ValueError("the number counts up")
        self.number = frame.pop("id")
        self.frames.append(json.dumps(frame, separators=(",", ":")))
        if frame == {"op": "GET_LIST"}:
            rows = self.rows()
            for start in range(0, len(rows), 180):
                notify(UNITS, rows[start : start + 180])
            return
        keys = ["t", "ch", "act", *(("mac",) if frame.get("t") == "NODE" else ())]
        if list(frame) not in (keys, [*keys, "dur"]) or frame["ch"] != "MOTOR1":
            raise ValueError(f"neither app sends {frame} here")
        mac = MAIN if frame["t"] == "MASTER" else frame["mac"]
        motor, action, duration = self.motors.get(mac), frame["act"], frame.get("dur")
        if (frame["t"] == "NODE" and mac == MAIN) or motor is None:
            raise ValueError("a command for a unit that is not listed")
        if action == "STOP":
            if duration is not None:
                raise ValueError("STOP has no duration")
            self.event(notify, "ACK", mac, status="ACCEPTED", relay="IDLE")
            if motor.direction:
                self.done(notify, motor, "STOPPED", now_ms)
            return
        if action not in _OTHER_END or (duration is not None and not 0 < duration <= 65000):
            raise ValueError("invalid movement")
        if self.busy is not None:
            self.event(notify, "ACK", mac, status="REJECTED_BUSY", busy=self.busy)
            return
        if motor.direction:
            raise ValueError("a start replaced a running motor without STOP")
        motor.direction, motor.started = action, now_ms
        self.event(notify, "ACK", mac, status="ACCEPTED", relay=action)
        left = motor.left_ms(action)
        endings = [(500, self.fault)] if self.fault else [
            (left, "END_REACHED" if left else "ALREADY_AT_END")
        ] if motor.senses else []
        if duration is not None:
            endings.append((duration, "STOPPED"))
        if endings:
            after, reason = min(endings)
            motor.timer = asyncio.get_running_loop().call_later(
                after / 1000, self._ran_out(notify, motor, reason or "", now_ms + after)
            )

    def _ran_out(self, notify: Notify, motor: Motor, reason: str, at_ms: int) -> Callable[[], None]:
        return lambda: self.done(notify, motor, reason, at_ms)

    def done(self, notify: Notify, motor: Motor, reason: str, now_ms: int) -> None:
        ran = motor.settle(now_ms)
        ends = {"reason": reason, "end": motor.end(), "run": ran} if self.reports_ends else {}
        self.event(notify, "MOTOR_DONE", motor.mac, relay="IDLE", **ends)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and name == "fault:link_loss" and self.lost_run and error == "BedNotConnectedError":
            return "The link dropped during a hold. The replay cannot reopen it to send STOP."
        if error == "ServiceValidationError" and name.startswith(
            ("head_", "back_", "legs_", "feet_", "preset_flat", "memory_")
        ):
            return "One motor per unit: the apps have no bed sections, flat or saved position."
        return None


def motors(case: str) -> tuple[Motor, ...]:
    return {
        # A main unit alone.
        "single": (Motor(MAIN),),
        # The main unit notices its ends, the third unit does not.
        "group": (Motor(MAIN), Motor(SECOND, travel_ms=8000), Motor(THIRD, senses=False, travel_ms=12000)),
        # Everything the older app reads.
        "older": (Motor(MAIN, senses=False), Motor(SECOND, senses=False, travel_ms=12000)),
    }[case]


# The entity keys of the additional units, which hide their addresses.
KEYS = {SECOND: "unit_2e93135f", THIRD: "unit_e2ad7052"}


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    if COMMAND not in services.get(f"a5f10000{_TAIL}", ()):
        return None
    case = route.receiver_options["units"]
    bed = Furniture(*motors(case), reports_ends=case != "older")
    extra = {
        "main:timed_open": timed_move("main", True, 2000),
        "main:timed_close": timed_move("main", False, 1500),
    }
    for number, mac in enumerate(list(bed.motors)[1:], 2):
        extra[f"unit_{number}:timed_open"] = timed_move(KEYS[mac], True, 2000)
        extra[f"unit_{number}:timed_close"] = timed_move(KEYS[mac], False, 1500)
    extra["list"] = method("async_refresh_diagnostics")
    extra["fault:link_loss"] = method("hold_control", "main_open", 1200)
    extra["after_reconnect:close"] = cover("main", "close")
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=450)
