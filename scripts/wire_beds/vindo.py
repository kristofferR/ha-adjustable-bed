"""Vindö 1.0.18 (108), frozen A63 report E-session/E-wire/E-motion/E-feedback.

Metro 567, 574 and 586 establish the subscriptions, raw position payloads,
motion bytes and release. Metro 590 and 592 establish light and massage writes.
Travel limits, speed, report cadence, watchdog and accessory state are synthetic.
"""

from __future__ import annotations

import asyncio

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_SUFFIX = "-338a-1024-8a49-009c0215f78a"
CONTROL_SERVICE = "99fa0001" + _SUFFIX
CONTROL = "99fa0002" + _SUFFIX
POSITION_SERVICE = "99fa0020" + _SUFFIX
LEGS = "99fa0027" + _SUFFIX
BACK = "99fa0028" + _SUFFIX
STOP = 0xFF
_DIRECTIONS = {
    0x00: (-1, -1),
    0x08: (0, -1),
    0x09: (0, 1),
    0x0A: (-1, 0),
    0x0B: (1, 0),
    0x34: (-1, -1),
    0x35: (1, -1),
    0x36: (-1, 1),
    0x37: (1, 1),
}
_IDLE = (0, 0)
_WATCHDOG_MS = 650
_MOTION_REPORT_MS = 173
_IDLE_REPORT_MS = 1300


class Vindo:
    """Turn two-byte GATT writes into motion and sample both current positions."""

    def __init__(self) -> None:
        self.subscriptions: list[str] = []
        self.position = [172_000, 115_000]  # One thousandth of a raw count per unit.
        self.direction = _IDLE
        self.motor_time_ms = 0
        self.expires_ms = 0
        self.last_report_ms = 0
        self.timer: asyncio.TimerHandle | None = None
        self.light = False
        self.brightness = 3
        self.massage = False
        self.massage_mode = 0
        self.intensity = [0, 0]

    def _advance(self, now_ms: int) -> None:
        elapsed = max(0, min(now_ms, self.expires_ms) - self.motor_time_ms)
        for axis, speed, limit in ((0, 75, 440_000), (1, 60, 335_000)):
            moved = self.position[axis] + elapsed * speed * self.direction[axis]
            self.position[axis] = min(limit, max(0, moved))
        self.motor_time_ms = now_ms
        if now_ms >= self.expires_ms:
            self.direction = _IDLE

    def _publish(self, now_ms: int, notify: Notify) -> None:
        self.last_report_ms = now_ms
        for uuid in self.subscriptions:
            count = self.position[0 if uuid == BACK else 1] // 1000
            notify(uuid, count.to_bytes(2, "little"))

    def _tick(self, notify: Notify) -> None:
        now_ms = round(asyncio.get_running_loop().time() * 1000)
        self.timer = None
        self._advance(now_ms)
        self._publish(now_ms, notify)
        self._schedule(now_ms, notify)

    def _schedule(self, now_ms: int, notify: Notify) -> None:
        if self.direction != _IDLE:
            delay = min(_MOTION_REPORT_MS, self.expires_ms - now_ms)
            self.timer = asyncio.get_running_loop().call_later(delay / 1000, self._tick, notify)

    def _write(self, opcode: int, now_ms: int, notify: Notify) -> None:
        if opcode in _DIRECTIONS:
            self.direction = _DIRECTIONS[opcode]
            self.expires_ms = now_ms + _WATCHDOG_MS
            if self.timer is None:
                self._schedule(now_ms, notify)
        elif opcode == STOP:
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
                self._publish(now_ms, notify)
            self.direction = _IDLE
        elif opcode in (0x92, 0x93, 0x94):
            self.light = not self.light if opcode == 0x94 else opcode == 0x92
        elif opcode in (0x9E, 0x9F):
            self.brightness = min(5, max(0, self.brightness + (1 if opcode == 0x9E else -1)))
        elif opcode == 0x80:
            self.massage = False
            self.massage_mode = 0
        elif opcode == 0x91:
            self.massage = not self.massage
        elif opcode == 0x81:
            self.massage_mode = (self.massage_mode + 1) % 5
        elif 0x8D <= opcode <= 0x90:
            axis, step = divmod(opcode - 0x8D, 2)
            self.intensity[axis] = min(5, max(0, self.intensity[axis] + (1 if step == 0 else -1)))
        else:
            raise ValueError(f"unknown Vindö opcode {opcode:#04x}")

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        self._advance(now_ms)
        if action == "subscribe":
            if (self.subscriptions, uuid) == ([], LEGS):
                self.subscriptions.append(uuid)
            elif (self.subscriptions, uuid) == ([LEGS], BACK):
                self.subscriptions.append(uuid)
                self._publish(now_ms, notify)
            else:
                raise ValueError("expected Vindö subscriptions in legs, back order")
        elif action == "before":
            # Refresh a stationary sample on a poll boundary if the periodic
            # motor samples have stopped. Idle report cadence is unverified.
            if self.subscriptions and now_ms - self.last_report_ms >= _IDLE_REPORT_MS:
                self._publish(now_ms, notify)
        elif action == "write":
            if self.subscriptions != [LEGS, BACK] or uuid != CONTROL or len(data) != 2 or data[1]:
                raise ValueError("expected Vindö control frame after both subscriptions")
            self._write(data[0], now_ms, notify)
        elif action == "disconnect":
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            self.direction = _IDLE
            self.subscriptions.clear()
        else:
            raise ValueError(f"unexpected Vindö GATT operation {action}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared and name == "memory_recall_1" and error == "ServiceValidationError"
            and detail == "Memory 1 on Contract Test Bed is empty. Save a position to it first."
        ):
            return "The original first recall tests an empty app-local favorite (A63 E-memory)"
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    if (
        route.bed_type != "vindo" or route.variant not in (None, "auto")
        or CONTROL not in services.get(CONTROL_SERVICE, ())
        or not {BACK, LEGS}.issubset(services.get(POSITION_SERVICE, ()))
    ):
        return None
    return Recipe(
        Vindo(),
        renew=(1250, 750),
        extra={
            "memory_recall_1:saved": method("preset_memory", 1),
            "stop_notify": method("stop_notify"),
        },
    )
