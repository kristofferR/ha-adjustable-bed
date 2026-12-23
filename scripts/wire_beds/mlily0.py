"""MLILY 3.1.1 (com.richmat.mlily0, 31100), P1 Nordic and P2 W1 through W5.

The product and GATT fixtures transcribe the 2026-11-27 queue156-inputs01
action catalog, variant inventory and GATT routes. The 2026-12-05 addendum
Q1/Q2 covers restored alarms and ACKs. The MLILY 3.1.1 section of the Richmat
guide covers press-only Mode releases and the two direct BLE speaker panels.

The product/transport combinations, GATT properties, loss, feedback timing
and travel are synthetic. Sample N-MOTOR on the first two delivered ticks
of a movement using the replay vector's fixed type and heights. Only the angle
varies. These diagnostics establish no physical motor mapping. The light and
massage reports are synthetic N-WHITE and N-MASSAGE examples. Alarm ACKs
arrive at the high countdown write, before any repeat selector. Link loss
freezes travel at the last delivered tick and drops unfinished transactions.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import TypedDict

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_FIXTURES = Path(__file__).resolve().parents[2] / "tests/fixtures/mlily0"
_ADD = bytes.fromhex("6e07010177")
_CANCEL = bytes.fromhex("6e07010278")
_TRACK = {0xD2, 0xD3, 0xD7}
# Q1 and the frozen reapply frames in test_mlily0. Restoring rebuilds the
# enum without the picker override. Only these actions have differing codes.
_RESTORED = {
    "ReadingPosition": 0xF2,
    "YogaPosition": 0x6B,
    "HelpGetUp": 0x59,
    "SleepPosition": 0x8E,
    "MemoryPosition2": 0x2F,
}


class _Key(TypedDict):
    name: str
    short: int
    save: int | None


class _Product(TypedDict):
    key: str
    repeat: bool
    groups: list[list[_Key]]


@cache
def _products() -> dict[str, _Product]:
    rows: list[_Product] = json.loads((_FIXTURES / "products.json").read_text())
    return {row["key"]: row for row in rows}


@cache
def _writers() -> dict[str, tuple[str, bool]]:
    rows: list[dict[str, str]] = json.loads((_FIXTURES / "gatt.json").read_text())
    return {
        row["service"].lower(): (row["write"].lower(), row["name"] == "bleServiceUUIDNordic")
        for row in rows
    }


def _report(category: int, subtype: int, *fields: int) -> bytes:
    body = bytes((0x6E, 0x20, 7 + len(fields), category, subtype, 2, *fields))
    return body + bytes((sum(body) & 0xFF,))


class Mlily:
    # A synthetic loss at 250 ms is noticed at the next scheduled refresh.
    loss_deadline_ms = 300

    def __init__(self, product: _Product, tx: str, rx: str, *, nordic: bool, loss: bool) -> None:
        self.tx, self.rx, self.nordic = tx, rx, nordic
        self.loss = loss
        self.lost_moving = False
        self.subscribed = False
        self.last_ms = 0
        self.held: int | None = None
        self.ticks = 0
        motors, equipment, modes, alarm, memory = product["groups"]
        self.moves: dict[int, tuple[str, int]] = {}
        for key in motors:
            name = key["name"]
            axis = name.removesuffix("Up").removesuffix("Down")
            self.moves[key["short"]] = (axis, 1 if name.endswith("Up") else -1)
        self.positions = {axis: 3000 for axis, _ in self.moves.values()}
        self.presets: dict[int, dict[str, int]] = {}
        self.saves = {k["save"]: k["short"] for k in modes + memory if k["save"] is not None}
        self.keys = {k["short"] for k in modes + memory + equipment}
        self.release = {k["short"] for k in modes if k["save"] is None}
        self.music = product["key"] in {"bedm10", "bedm3promusic"}
        if self.music:
            self.keys.update(_TRACK, (0xC4, 0xD8))
            self.release.update(_TRACK)
        self.light = False
        self.clock: tuple[int, int, int] | None = None
        self.pending_clock: tuple[int, int] | None = None
        self.wake = {k["short"] for k in alarm}
        self.wake.update(_RESTORED[k["name"]] for k in alarm if k["name"] in _RESTORED)
        self.repeat = product["repeat"]
        self.low: int | None = None
        self.pending_alarm: tuple[int, int] | None = None
        self.alarm: tuple[int, int, bool] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None:
                raise ValueError("Missing MLILY STOP before next command")
            if self.pending_clock or self.low is not None or self.pending_alarm:
                raise ValueError("Incomplete MLILY clock or alarm sequence")
        elif action == "disconnect":
            self.lost_moving = self.loss and self.held == 0x25 and self.ticks == 2
            self.held = self.low = self.pending_clock = self.pending_alarm = None
            self.subscribed = False
        elif action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
            self.last_ms = now_ms
        elif action == "write" and self.subscribed and uuid == self.tx:
            if now_ms - self.last_ms < 100:
                raise ValueError("MLILY writes require 100 ms spacing")
            self._write(data, now_ms - self.last_ms, notify)
            self.last_ms = now_ms
        else:
            raise ValueError(f"Unexpected MLILY {action} on {uuid}")
        return b""

    def _write(self, data: bytes, elapsed: int, notify: Notify) -> None:
        if self.nordic and len(data) == 1:
            op, a, b = 1, 0, data[0]
        elif len(data) == 5 and data[0] == 0x6E and sum(data[:4]) & 0xFF == data[4]:
            op, a, b = data[1:4]
        else:
            raise ValueError("Invalid MLILY frame or checksum")
        if self.pending_clock:
            if (op, b) != (0x14, 0xFF) or a >= 60:
                raise ValueError("Expected MLILY clock seconds")
            self.clock = (*self.pending_clock, a)
            self.pending_clock = None
        elif self.low is not None:
            minutes = 256 * a + self.low
            if op != 6 or not (minutes == b == 0 or 1 <= minutes <= 1440 and b in self.wake):
                raise ValueError("Invalid MLILY alarm countdown or preset")
            self.low = None
            if minutes and self.repeat:
                self.pending_alarm = (minutes, b)
            else:
                self.alarm = (minutes, b, False) if minutes else None
            notify(self.rx, _ADD if minutes else _CANCEL)
        elif self.pending_alarm:
            if (op, b) != (0x14, 0xFE) or a not in (0, 1):
                raise ValueError("Expected MLILY repeat selector")
            self.alarm = (*self.pending_alarm, bool(a))
            self.pending_alarm = None
        elif op == 1 and a == 0 and self.nordic == (len(data) == 1):
            self._key(b, elapsed, notify)
        elif self.held is not None:
            raise ValueError("MLILY setting before STOP")
        elif op == 0x13 and a < 24 and b < 60:
            self.pending_clock = (a, b)
        elif op == 5 and b == 0 and self.wake:
            self.low = a
        elif not self.nordic and (op, a, b) == (2, 1, 0):
            return  # Framed Exit Limit has its own prefix and no reply.
        elif self.music and op == 0x88 and ((a == 0xD1 and b <= 15) or (a == 0xD2 and b <= 3)):
            return  # Volume and Music Sync stay framed on Nordic too.
        else:
            raise ValueError(f"Unavailable MLILY frame {data.hex()}")

    def _key(self, code: int, elapsed: int, notify: Notify) -> None:
        if self.held is not None:
            if code != 0x6E and not (self.held == code and code in self.moves):
                raise ValueError("MLILY key changed before STOP")
            if self.held in self.moves:
                axis, direction = self.moves[self.held]
                # One raw angle unit per 100 ms until STOP, including the final interval.
                value = self.positions[axis] + direction * elapsed
                self.positions[axis] = min(25500, max(0, value))
        if code == 0x6E:
            self.held = None
        elif code in self.moves:
            self.ticks = self.ticks + 1 if self.held is not None else 1
            self.held = code
            if self.ticks <= 2:
                axis, _ = self.moves[code]
                angle = self.positions[axis] // 100
                notify(self.rx, _report(1, 2, 0, 0, 100, 1, angle, 0x2C, 1))
        elif code in self.saves:
            self.presets[self.saves[code]] = self.positions.copy()
        elif code == 0 and self.nordic:
            return  # Nordic Exit Limit.
        elif code in self.keys:
            if code in self.release:
                self.held = code
            if code == 0x31:
                self.positions = dict.fromkeys(self.positions, 0)
            elif code in self.presets:
                self.positions = self.presets[code].copy()
            elif code == 0x3C:
                self.light = not self.light
                notify(self.rx, _report(3, 1, 0, int(self.light)))
            elif code == 0x5E:
                notify(self.rx, _report(2, 6, 0, 0))
        else:
            raise ValueError(f"Unavailable MLILY key {code:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in {"head_up", "head_down"}
            and "Pillow" not in self.positions
            and (error, detail)
            == ("ValueError", "Action unavailable for this MLILY Remote product")
        ):
            return "Only HP and NL400 have a separate pillow actuator"
        if (
            declared
            and self.lost_moving
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "MLILY Remote BLE session changed")
        ):
            return "The link dropped between the second and third head-down ticks"
        return None


def _alarm(wake: str, *, daily: bool = False) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": wake != "none",
                "hour": 2 if daily else 8,
                "minute": 30 if daily else 4,
                "wake_action": wake,
                "weekdays": list(range(7)) if daily else [],
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    product = _products().get(route.variant or "")
    if route.bed_type != "mlily0" or not product or len(services) != 1:
        return None
    ((service, chars),) = services.items()
    writer = _writers().get(service)
    if not writer:
        return None
    tx, nordic = writer
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "write-without-response", "notify"))
    # The app selects the first NOTIFY on the service irrespective of its UUID.
    rx = next((c for c in chars if "notify" in props.get(c, default)), None)
    if tx not in chars or "write" not in props.get(tx, default) or rx is None:
        return None

    loss = route.receiver_options.get("link_loss") is True
    bed = Mlily(product, tx, rx, nordic=nordic, loss=loss)
    extra: dict[str, Description] = {}
    if loss:
        extra["fault:link_loss"] = method("hold_control", "mlily0_HeadDown", 1000)
        extra["after_reconnect:head"] = method("hold_control", "mlily0_HeadUp", 300)
    observed = {}
    if bed.wake:
        wake = {
            "M2Pro": "deep_sleep",
            "bedM6": "memory_2",
            "bedsa": "memory_2",
            "bedc": "reading",
            "bedHP": "lounge",
            "bedpowercool": "flat",
        }.get(product["key"], "memory_1")
        extra["alarm:once"] = _alarm(wake)
        if bed.repeat:
            extra["alarm:daily"] = _alarm(wake, daily=True)
        extra["alarm:cancel"] = _alarm("none")
        for name in extra:
            if name.startswith("alarm:"):
                observed[name] = ("last_acknowledged_alarm",)
        if route.receiver_options.get("restored_alarm") is True:
            observed["button:mlily0_reapply_alarm"] = ("last_acknowledged_alarm",)
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        lease_control="mlily0_HeadUp",
        renew=(1200, 800),
        observe_after_notify=("events",),
        observe_after=observed,
        extra=extra,
        loss_after_ms=250 if loss else None,
    )
