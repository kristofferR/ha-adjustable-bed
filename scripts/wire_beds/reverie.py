"""Reverie Remote 1.2, Mattress1st 1.3 and Nightstand 3.3.3.8 union 005.

Chosen initial readings, travel rates and report cadence are synthetic.
The two remote apps have no usable position parser. Only Nightstand reads
the nine-byte Service108 report or separate generic GATT characteristics.
"""

from __future__ import annotations

import asyncio
from functools import reduce
from operator import xor

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("mattress1st", "reverie_remote", "reverie", "reverie_nightstand", "reverie_pairlink")
_CHAR = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
_BASE = "db8010{:02x}-f324-29c3-38d1-85c0c2e86885"


class Motion:
    def __init__(self) -> None:
        self.levels = [28, 19, 36]
        self.massage = [3, 2]
        self.memory = {n: [8 * n, 4 * n, 36] for n in range(1, 5)}
        self.speed = [0, 0, 0]
        self.last = 0
        self.timer: asyncio.TimerHandle | None = None

    def advance(self, now: int) -> None:
        elapsed = now - self.last
        if elapsed >= 50:
            self.levels = [
                min(100, max(0, x + speed * (elapsed // 50)))
                for x, speed in zip(self.levels, self.speed, strict=True)
            ]
            self.last += elapsed // 50 * 50

    def run(self, axis: int, speed: int, now: int, notify: Notify) -> None:
        self.advance(now)
        self.speed[axis] = speed
        self.last = now
        self.report(axis, notify)
        if self.timer:
            self.timer.cancel()
        if any(self.speed):
            loop = asyncio.get_running_loop()
            started = loop.time()

            def tick() -> None:
                self.advance(now + round((loop.time() - started) * 1000))
                for index, direction in enumerate(self.speed):
                    if direction:
                        self.report(index, notify)
                self.timer = loop.call_later(0.2, tick)
            self.timer = loop.call_later(0.2, tick)

    def report(self, axis: int, notify: Notify) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        if self.timer:
            self.timer.cancel()
        self.speed[:] = [0, 0, 0]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


class Service108(Motion):
    def __init__(self, app: str) -> None:
        super().__init__()
        self.app = app
        self.light = 0
        self.timeout = 0
        self.wave = 0

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (self.app == "mattress1st" and name == "probe:blocked_hold" and error == "BedNotConnectedError"
                and detail.startswith("Movement, Zero gravity and relative massage require a compatible ESPHome proxy")):
            return "This receiver only offers writes with response. Movement needs bounded release."
        return None

    def report(self, axis: int, notify: Notify) -> None:
        if self.app == "reverie":
            sample = bytes([0x55, 0, *self.levels[:2], *self.massage, 0, 0])
            notify(_CHAR, sample + bytes([reduce(xor, sample)]))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.stop()
        if action == "subscribe" and self.app == "reverie":
            self.report(0, notify)
        if action != "write":
            return b""
        self.advance(now_ms)
        if uuid != _CHAR or data[0] != 0x55:
            raise ValueError("wrong 108 characteristic or header")
        op = data[1]
        remote = self.app != "reverie"
        if op in {0x5A, 0x5F} and remote and len(data) == 4:
            value = int.from_bytes(data[2:])
            if op == 0x5A:
                self.light = value
            else:
                self.timeout = value
            return b""
        length = 4 if op in {0x51, 0x52, 0x53, 0x54, 0x5B} else 2 if op == 0x55 and remote else 3
        if len(data) != length or reduce(xor, data):
            raise ValueError(f"bad Service108 XOR: {data.hex()}")
        if op in {1, 2, 3, 4}:
            self.run((op - 1) % 2, 1 if op < 3 else -1, now_ms, notify)
            return b""
        if op == 255:
            self.stop()
        elif op in {5, 0x15, 0x16}:
            self.levels[:2] = {5: [0, 0], 0x15: [38, 29], 0x16: [19, 0]}[op]
        elif 0x11 <= op <= 0x14:
            self.levels = self.memory[op - 0x10].copy()
        elif 0x21 <= op <= 0x24:
            self.memory[op - 0x20] = self.levels.copy()
        elif 0x31 <= op <= 0x34:
            zone = (op - 1) % 2
            self.massage[zone] = min(10, max(0, self.massage[zone] + (1 if op < 0x33 else -1)))
        elif op == 0x35:
            self.massage[:] = [0, 0]
        elif 0x40 <= op <= 0x4A:
            self.wave = op - 0x40
        elif op in {0x51, 0x52}:
            self.levels[op - 0x51] = data[2]
        elif op in {0x53, 0x54}:
            self.massage[op - 0x53] = data[2]
        elif op == 0x55:
            self.light = 0 if self.light else 100
        elif op == 0x5B:
            self.light = data[2]
        elif op != 0:
            raise ValueError(f"unknown 108 opcode {op:x}")
        self.report(0, notify)
        return b""


class LinearGatt(Motion):
    def __init__(self) -> None:
        super().__init__()
        self.other = {0xA0: b"\x40", 0xA7: bytes([1, 64, 21, 37, 74]), 0x80: b"\x01"}

    def report(self, axis: int, notify: Notify) -> None:
        notify(_BASE.format((0x41, 0x42, 0x40)[axis]), bytes([self.levels[axis]]))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.stop()
        if action not in {"read", "write", "subscribe"}:
            return b""
        self.advance(now_ms)
        op = int(uuid[6:8], 16)
        if uuid != _BASE.format(op):
            raise ValueError("wrong Nightstand characteristic")
        if op in {0x20, 0x21, 0x22}:
            self.run((0x21, 0x22, 0x20).index(op), (0, 1, -1)[data[0]], now_ms, notify)
            return b""
        if op in {0x40, 0x41, 0x42}:
            axis = (0x41, 0x42, 0x40).index(op)
            if action == "write":
                self.levels[axis] = data[0]
            value = bytes([self.levels[axis]])
        elif op in {0x60, 0x61}:
            zone = 0x61 - op
            if action == "write":
                self.massage[zone] = data[0] // 4
            value = bytes([4 * self.massage[zone]])
        elif op == 0xD0:
            mode = data[0]
            if mode in range(4, 8):
                self.levels = self.memory[mode - 3].copy()
            elif mode in range(84, 88):
                self.memory[mode - 83] = self.levels.copy()
            elif mode in {1, 2, 3}:
                self.levels[:2] = {1: [38, 29], 2: [19, 0], 3: [0, 0]}[mode]
            for axis in range(3):
                self.report(axis, notify)
            return b""
        elif op in self.other:
            if action == "write":
                self.other[op] = data
            return self.other[op]
        else:
            raise ValueError(f"unexpected Nightstand characteristic {op:x}")
        if action != "read":
            notify(uuid, value)
        return value


def build(route: Route) -> Recipe | None:
    hold = FiniteProbe(
        {"method": "hold_control", "args": ["back_up", 10000], "kwargs": {}}, 2000, 1375, "hold_probe",
    )
    if route.bed_type == "reverie_pairlink":
        from ._pairlink import Pairlink

        return Recipe(
            Pairlink(), finite=hold, startup=({"wait_ms": 200},), variant="R510L",
            extra={
                "probe:all_selectors": {"method": "async_request_state", "args": [], "kwargs": {}},
                "probe:head_down": {"method": "massage_head_down", "args": [], "kwargs": {}},
                "probe:foot_down": {"method": "massage_foot_down", "args": [], "kwargs": {}},
            },
        )
    if route.bed_type == "reverie_nightstand":
        return Recipe(LinearGatt(), startup=("settle_notifications",), finite=hold)
    if route.bed_type == "mattress1st":
        blocked = "write-without-response" not in route.layout["properties"][_CHAR]
        probe = {"method": "hold_control", "args": ["back_up", 500], "kwargs": {}}
        return Recipe(
            Service108(route.bed_type), connect=("async_on_connect",), blocked_hold=blocked,
            extra={"probe:blocked_hold": probe} if blocked else {},
            scanner={
                "backend": "esphome", "source": "wire-snapshot", "rssi": -53, "connectable": True,
                "advertisement_hex": "080952657665726965",
            },
        )
    if route.bed_type == "reverie_remote":
        return Recipe(Service108(route.bed_type), connect=("async_on_connect",))
    return Recipe(Service108(route.bed_type), startup=("settle_notifications",))
