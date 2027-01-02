"""Reverie Remote 1.2, Serta Motion Signature 1.8, Mattress1st 1.3 and Nightstand 3.3.3.8.

The three legacy reports define the outbound PLC commands. Nightstand 002 and
union-repair-005 supply the P1 and P2 state formats and the corrected P4
session. The model uses synthetic positions, presets, travel and report timing.
P2 fills the unparsed report bytes with zero. The legacy apps leave their
notification payloads opaque. Their alarm is a phone timer that dispatches
ordinary motor and massage commands. The GATT properties are scenario inputs;
the apps leave the ATT write type to Android.
"""

from __future__ import annotations

import asyncio
from functools import reduce
from operator import xor

from scripts.wire_calls import method

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("mattress1st", "skye_nightstand", "purple_powerbase", "serta_motion_signature", "reverie_remote", "reverie", "reverie_nightstand", "reverie_pairlink")
_CHAR = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
_BASE = "db8010{:02x}-f324-29c3-38d1-85c0c2e86885"
_POSITIONS = (0x41, 0x42, 0x40)
_MOTION = (0x21, 0x22, 0x20)
_BLOCKED_DETAIL = (
    "Movement, Zero gravity and relative massage require a compatible ESPHome proxy and a receiver that "
    "supports writes without response. Use the bed’s remote for those controls on this connection."
)


def not_offered(detail: str) -> str | None:
    """Explain a refused control of a base such as the 3E."""
    if detail.startswith(("Model 3E ", "This model does not support")):
        return "The app shows this base head and foot movement, Flat and the light only."
    return None


class Motion:
    def __init__(self, *, feedback: bool = True) -> None:
        self.feedback = feedback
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
            self.timer = None
        if self.feedback and any(self.speed):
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

    def stop(self, now: int) -> None:
        self.advance(now)
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.speed[:] = [0, 0, 0]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None if declared or error != "ValueError" else not_offered(detail)


class Service108(Motion):
    def __init__(self, *, feedback: bool, blocked: bool = False, opaque: bool = False) -> None:
        super().__init__(feedback=feedback or opaque)
        self.remote = not feedback
        self.opaque = opaque
        self.blocked = blocked

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.blocked
            and declared
            and name == "probe:blocked_hold"
            and error == "BedNotConnectedError"
            and detail == _BLOCKED_DETAIL
        ):
            return "This receiver only offers writes with response. Movement needs bounded release."
        return super().intended(name, error, detail, declared=declared)

    def report(self, axis: int, notify: Notify) -> None:
        if self.opaque:
            # Serta logs a string. Exercise the callback without claiming a response format.
            notify(_CHAR, str(self.levels[:2]).encode())
        elif self.feedback:
            notify(_CHAR, bytes([0, 0, *self.levels[:2], *self.massage, 0, 0, 0]))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.stop(now_ms)
        if action == "subscribe":
            if uuid != _CHAR:
                raise ValueError("wrong Service108 notification characteristic")
            self.report(0, notify)
        if action != "write":
            return b""
        self.advance(now_ms)
        if uuid != _CHAR or len(data) < 2 or data[0] != 0x55:
            raise ValueError("wrong 108 characteristic or header")
        op = data[1]
        remote = self.remote
        if remote and op in {0x5A, 0x5F} and len(data) == 4:
            # The legacy remote sends a full u16 for brightness and timeout.
            return b""
        length = 4 if op in {0x51, 0x52, 0x53, 0x54, 0x5B} else 3
        if remote and op == 0x55:
            length = 2
        if len(data) != length or reduce(xor, data):
            raise ValueError(f"bad Service108 XOR: {data.hex()}")
        if op in {1, 2, 3, 4}:
            self.run((op - 1) % 2, 1 if op < 3 else -1, now_ms, notify)
            return b""
        if op == 255:
            self.stop(now_ms)
        elif op in {5, 0x15, 0x16}:
            self.stop(now_ms)
            self.levels[:2] = {5: [0, 0], 0x15: [38, 29], 0x16: [19, 0]}[op]
        elif 0x11 <= op <= 0x14:
            self.stop(now_ms)
            self.levels = self.memory[op - 0x10].copy()
        elif 0x21 <= op <= 0x24:
            self.memory[op - 0x20] = self.levels.copy()
        elif 0x31 <= op <= 0x34:
            zone = (op - 1) % 2
            self.massage[zone] = min(10, max(0, self.massage[zone] + (1 if op < 0x33 else -1)))
        elif op == 0x35:
            self.massage[:] = [0, 0]
        elif op in {0x51, 0x52}:
            self.levels[op - 0x51] = data[2]
        elif op in {0x53, 0x54}:
            self.massage[op - 0x53] = data[2]
        elif op not in ({0, 0x41, 0x42, 0x55} if remote else {0x5B, *range(0x40, 0x4A)}):
            # Nightstand 002 calls 55 5B 00 0E an LED diagnostic. The legacy
            # lights_toggle probe verifies transmission only. The nine-byte
            # reply contains no light state.
            raise ValueError(f"unknown 108 opcode {op:x}")
        self.report(0, notify)
        return b""


class LinearGatt(Motion):
    def __init__(self) -> None:
        super().__init__()
        # Synthetic coupling: A0 and A7 expose the same brightness. Dimming
        # through the one-byte characteristic preserves the RGB channels.
        self.rgb = bytes([1, 64, 21, 37, 74])
        self.wave = b"\x01"

    def report(self, axis: int, notify: Notify) -> None:
        notify(_BASE.format(_POSITIONS[axis]), bytes([self.levels[axis]]))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.stop(now_ms)
        if action not in {"read", "write", "subscribe"}:
            return b""
        self.advance(now_ms)
        op = int(uuid[6:8], 16)
        if uuid != _BASE.format(op):
            raise ValueError("wrong Nightstand characteristic")
        if op in _MOTION and action == "write" and data in (b"\x00", b"\x01", b"\x02"):
            self.run(_MOTION.index(op), (0, 1, -1)[data[0]], now_ms, notify)
            return b""
        if op in _POSITIONS:
            axis = _POSITIONS.index(op)
            if action == "write":
                if len(data) != 1 or data[0] > 100:
                    raise ValueError("Nightstand position must be one percentage byte")
                self.levels[axis] = data[0]
                self.run(axis, 0, now_ms, notify)
                return b""
            value = bytes([self.levels[axis]])
        elif op in {0x60, 0x61}:
            zone = 0x61 - op
            if action == "write":
                if len(data) != 1 or data[0] % 4 or data[0] > 40:
                    raise ValueError("Nightstand massage level must be a scaled strength byte")
                self.massage[zone] = data[0] // 4
            value = bytes([4 * self.massage[zone]])
        elif op == 0xD0 and action == "write" and len(data) == 1:
            mode = data[0]
            if mode in range(4, 8):
                self.stop(now_ms)
                self.levels = self.memory[mode - 3].copy()
            elif mode in range(0x84, 0x88):
                self.memory[mode - 0x83] = self.levels.copy()
                return b""
            elif mode in {1, 2, 3}:
                self.stop(now_ms)
                self.levels[:2] = {1: [38, 29], 2: [19, 0], 3: [0, 0]}[mode]
            else:
                raise ValueError(f"unknown Nightstand preset {mode}")
            for axis in range(3):
                self.report(axis, notify)
            return b""
        elif op == 0xD0 and action == "write" and len(data) == 10 and not any((data[0], *data[4:])):
            # R650 has no mode bytes for its presets: it gets the three positions.
            self.stop(now_ms)
            self.levels = list(data[1:4])
            for axis in range(3):
                self.report(axis, notify)
            return b""
        elif op in {0xA0, 0xA7}:
            if action == "write":
                if op == 0xA0 and len(data) == 1:
                    self.rgb = self.rgb[:1] + data + self.rgb[2:]
                elif op == 0xA7 and len(data) == 5 and data[0] == 1:
                    self.rgb = data
                else:
                    raise ValueError("invalid Nightstand light frame")
            if action == "read":
                return self.rgb[1:2] if op == 0xA0 else self.rgb
            return b""
        elif op == 0x80:
            if action == "write":
                self.wave = data
            return self.wave if action == "read" else b""
        else:
            raise ValueError(f"unexpected Nightstand characteristic {op:x}")
        if action != "read":
            notify(uuid, value)
        return value if action == "read" else b""


def build(route: Route) -> Recipe | None:
    if route.bed_type == "skye_nightstand":
        from . import _skye

        return _skye.build(route)
    if route.bed_type == "purple_powerbase":
        from . import _purple_powerbase

        return _purple_powerbase.build(route)
    position = {
        "probe:head_position_42": {
            "method": "set_motor_position",
            "args": ["back", 42],
            "kwargs": {},
        }
    }
    # The P1 and P4 controllers have a timed action without renewable holds.
    hold = FiniteProbe(
        {"method": "hold_control", "args": ["back_up", 200], "kwargs": {}},
        150,
        100,
    )
    if route.bed_type == "reverie_pairlink" and route.variant == "R510L":
        from ._pairlink import Pairlink

        return Recipe(
            Pairlink(),
            finite=hold,
            startup=({"wait_ms": 200},),
            extra={
                **position,
                "probe:all_selectors": {"method": "async_request_state", "args": [], "kwargs": {}},
                "probe:head_down": {"method": "massage_head_down", "args": [], "kwargs": {}},
                "probe:foot_down": {"method": "massage_foot_down", "args": [], "kwargs": {}},
                "fault:link_loss": {"method": "move_head_up", "args": [], "kwargs": {}},
                "probe:after_reconnect": {"method": "move_head_stop", "args": [], "kwargs": {}},
            },
            loss_after_ms=3,
        )
    if route.bed_type == "reverie_nightstand" and route.variant in {None, "Other", "7HT", "R650", "3E"}:
        return Recipe(
            LinearGatt(),
            startup=("settle_notifications",),
            finite=hold,
            extra={
                **(position if route.variant != "3E" else {}),
                "probe:dim": method("set_light_level", 49),
                "probe:off": method("lights_off"),
                "probe:read_off": method("read_light_state"),
                "probe:on": method("lights_on"),
                "probe:read_on": method("read_light_state"),
            },
        )
    if route.bed_type == "mattress1st":
        blocked = "write-without-response" not in route.layout["properties"][_CHAR]
        probe = {"method": "hold_control", "args": ["back_up", 500], "kwargs": {}}
        return Recipe(
            Service108(feedback=False, blocked=blocked),
            blocked_hold=blocked,
            extra={"probe:blocked_hold": probe} if blocked else {},
            renew=None if blocked else (1200, 800),
        )
    if route.bed_type == "serta_motion_signature":
        return Recipe(
            Service108(feedback=False, opaque=True),
            renew=(1200, 800),
            extra={
                "probe:wake_up": method(
                    "run_wake_up", head_massage=5, foot_massage=5,
                    head_target=25, foot_target=10, auto_off_seconds=3,
                ),
            },
        )
    if route.bed_type == "reverie_remote":
        return Recipe(Service108(feedback=False), renew=(1200, 800))
    if route.bed_type == "reverie":
        return Recipe(
            Service108(feedback=True),
            startup=("settle_notifications",),
            renew=(1200, 800),
            extra=position if route.variant != "3E" else {},
        )
    return None
