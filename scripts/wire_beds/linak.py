"""LINAK reference outputs from the frozen Bed Control 6.0.9 report.

AA Control My Bed 6.1.3, Carpe Diem Beds 5.2.5 and Tempur Relax Control
6.1.3 supply their own masks and timer behavior. The iloom 1.0.17 and
Leggett & Platt Performance 1.0 reports have only one-byte releases.

The byte layout and motor selectors come from the app parsers. Speed, travel,
starting extensions, notification cadence and timer response latency are synthetic.
Tempur rests after a sample period without refresh. FE 00 is only a wake command.
"""

from __future__ import annotations

import asyncio

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_SUFFIX = "-338a-1024-8a49-009c0215f78a"
_CONTROL = "99fa0002" + _SUFFIX
_ERROR = "99fa0003" + _SUFFIX
_MASK = "99fa0029" + _SUFFIX
_TIMER = "99fa0051" + _SUFFIX
_NAME = "00002a00-0000-1000-8000-00805f9b34fb"
# Mask bits 3..7 select BASE, FEET, HEAD, LEGS, BACK in reference UUID order.
_REFERENCES = tuple(f"99fa002{i}{_SUFFIX}" for i in range(4, 9))
_MOTORS = (2, 1, 0, 3, 4)  # opcode pairs 02/03 .. 0a/0b
_RECALL = (0x0E, 0x0F, 0x0C, 0x44)
_STORE = (0x38, 0x39, 0x3A, 0x45)
_TOP = 500
_SPEED = 5  # Signed 12-bit speed, scaled by 0.09765625 extension units/s.
_PERIOD_MS = 250
_NO_LINK = (
    "BedNotConnectedError",
    "The bed is not connected. Check that it is powered on and in range, then try again.",
)


class Linak:
    loss_write_count = 3
    loss_deadline_ms = 321

    def __init__(self, variant: str | None) -> None:
        self.variant = variant
        self.mask = {
            "bed_control": 0xF8,
            "aa_control_my_bed": 0xC0,
            "carpe_diem": 0xC0,
            "tempur_relax": 0xF8,
        }.get(variant or "", 0)
        self.positions = {i: 150 for i in range(5) if self.mask & (8 << i)}
        self.memories = [dict.fromkeys(self.positions, n) for n in (75, 125, 225, 300)]
        self.targets: dict[int, int] = {}
        self.origin: dict[int, int] = {}
        self.started = 0
        self.opcode: int | None = None
        self.tick: asyncio.TimerHandle | None = None
        self.idle: asyncio.TimerHandle | None = None
        self.lost_moving = False
        self.timer = bytes.fromhex("20000000")
        self.pending_timer: bytes | None = None
        self.recurrence: int | None = None
        self.name = b"Pilot"

    def _reference(self, axis: int, now: int) -> bytes:
        speed = 0
        if axis in self.targets:
            start, target = self.origin[axis], self.targets[axis]
            direction = 1 if target > start else -1
            travel = round((now - self.started) * _SPEED * 0.09765625 / 10)
            distance = abs(target - start)
            self.positions[axis] = start + direction * min(distance, travel)
            if travel < distance:
                speed = direction * _SPEED
        extension = self.positions[axis]
        flags = 4 if extension == 0 else 2 if extension == _TOP else 0
        return (extension | flags << 16 | (speed & 0xFFF) << 20).to_bytes(4, "little")

    def _sample(self, now: int, notify: Notify) -> None:
        for axis, target in list(self.targets.items()):
            notify(_REFERENCES[axis], self._reference(axis, now))
            if self.positions[axis] == target:
                del self.targets[axis]
        if self.targets:
            self.tick = asyncio.get_running_loop().call_later(
                _PERIOD_MS / 1000, self._sample, now + _PERIOD_MS, notify
            )

    def _rest(self, now: int, notify: Notify) -> None:
        if self.tick:
            self.tick.cancel()
        for axis in list(self.targets):
            self._reference(axis, now)
            del self.targets[axis]
            notify(_REFERENCES[axis], self._reference(axis, now))
        self.opcode = None

    def _drive(self, opcode: int, now: int, notify: Notify) -> None:
        if self.idle:
            self.idle.cancel()
        if self.variant == "tempur_relax" and opcode != 0xFF:
            self.idle = asyncio.get_running_loop().call_later(
                _PERIOD_MS / 1000, self._rest, now + _PERIOD_MS, notify
            )
        if opcode == self.opcode:
            return  # Refresh continues the current motion without resetting its clock.
        self._rest(now, notify)
        self.opcode = opcode
        self.origin, self.started = self.positions.copy(), now
        if opcode in _RECALL:
            self.targets = self.memories[_RECALL.index(opcode)].copy()
        elif opcode in (0, 1):
            self.targets = dict.fromkeys(self.positions, opcode * _TOP)
        elif 2 <= opcode <= 11:
            axis = _MOTORS[opcode // 2 - 1]
            if axis in self.positions:
                self.targets[axis] = (opcode & 1) * _TOP
        elif 0x34 <= opcode <= 0x37:
            for axis, bit in ((3, 2), (4, 1)):
                if axis in self.positions:
                    self.targets[axis] = _TOP if opcode & bit else 0
        self._sample(now, notify)

    def _program_timer(self, data: bytes, notify: Notify) -> None:
        """Stage the event until the app sends recurrence and commit (C14–C16)."""
        if data == b"\x40" and self.variant in {"aa_control_my_bed", "tempur_relax"}:
            self.timer = bytes.fromhex("20000000")
        elif self.pending_timer is None:
            if len(data) not in (8, 12, 16, 20) or data[0] > 1 or data[3] != 1 or any(data[5::4]):
                raise ValueError("invalid LINAK timer event")
            self.pending_timer = data
            return
        elif self.recurrence is None:
            packed = int.from_bytes(data[1:], "little")
            if len(data) != 3 or data[0] != 0x10 or (packed & 0x7FF) > 1440:
                raise ValueError("expected LINAK timer recurrence")
            self.recurrence = packed
            return
        elif data == b"\x20":
            event = self.pending_timer
            self.timer = bytes([0x20 | event[0]]) + event[1:]
            notify(_TIMER, self.timer)
        else:
            raise ValueError("expected LINAK timer commit")
        self.pending_timer = self.recurrence = None

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "disconnect":
            self.lost_moving = bool(self.targets)
            if self.idle:
                self.idle.cancel()
            # Retire the old sample timer and keep the simulated extension for the next link.
            self._rest(now_ms, notify)
            return b""
        if action in {"read", "subscribe"} and uuid in _REFERENCES:
            axis = _REFERENCES.index(uuid)
            if axis in self.positions:
                value = self._reference(axis, now_ms)
                if action == "subscribe":
                    notify(uuid, value)
                return value
        if action == "read":
            return {
                _MASK: bytes([self.mask]),
                _ERROR: b"\x01\x00\x00",
                _TIMER: self.timer,
                _NAME: self.name,
            }.get(uuid, b"")
        if action != "write":
            return b""
        if uuid == _NAME:
            self.name = data
        elif uuid == _TIMER:
            self._program_timer(data, notify)
        elif uuid == _CONTROL and data:
            opcode = data[0]
            if opcode in _STORE:
                if data != bytes([opcode, 0]):
                    raise ValueError("invalid LINAK memory frame")
                for axis in self.targets:
                    self._reference(axis, now_ms)
                self.memories[_STORE.index(opcode)] = self.positions.copy()
            elif data == b"\xff" and self.variant in {"iloom", "performance_legacy"}:
                self._drive(opcode, now_ms, notify)
            elif len(data) == 2 and data[1] == 0:
                if opcode in _RECALL or opcode <= 11 or 0x34 <= opcode <= 0x37 or opcode == 0xFF:
                    self._drive(opcode, now_ms, notify)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.variant == "bed_control"
            and self.lost_moving
            and declared
            and name == "fault:link_loss"
            and (error, detail) == _NO_LINK
        ):
            return "The LINAK back hold loses its link before the next refresh and release"
        if (
            self.variant is None
            and name in {"memory_recall_1", "memory_program_1"}
            and error == "ValueError"
            and detail == "Linak memory 1 is not available"
        ):
            return "Standard receiver has no memory slots"
        if (
            self.variant == "iloom"
            and error == "ServiceValidationError"
            and detail.endswith("does not support this movement.")
        ):
            if name in {"head_up", "head_down", "feet_up", "feet_down"}:
                return "iloom exposes back and legs, with no separate head or feet axis"
            if name == "preset_flat":
                return "iloom exposes all-down as a held gesture, with no flat preset"
        return None


def build(route: Route) -> Recipe:
    bed = Linak(route.variant)
    if route.variant != "bed_control":
        return Recipe(bed)
    # One-shot at 03:00 exercises both values of bit 16 on the two clocks.
    extra = {}
    for enabled in (True, False):
        alarm = {
            "enabled": enabled,
            "hour": 3,
            "minute": 0,
            "weekdays": [],
            "wake_action": "memory_1" if enabled else "none",
            "massage": enabled,
            "light": enabled,
            "confirm_custom_position": enabled,
            "reference_time": "local_start",
            "record_identity": None,
        }
        extra[f"probe:alarm_{'once' if enabled else 'off'}"] = method(
            "configure_alarm", {"alarm": alarm}
        )
    loss = bool(route.receiver_options.get("link_loss"))
    if loss:
        extra["fault:link_loss"] = method("move_back_up")
        extra["fault:recovered"] = method("move_back_down")
    return Recipe(bed, extra=extra, loss_after_ms=275 if loss else None)
