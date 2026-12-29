"""LINAK reference outputs from the frozen Bed Control 6.0.9 and 6.2.0 reports.

AA Control My Bed 6.1.3, Carpe Diem Beds 5.2.5 and Tempur Relax Control
6.1.3 supply their own masks and timer behavior. The iloom 1.0.17 and
Leggett & Platt Performance 1.0 reports have only one-byte releases.

The ``mask`` receiver option builds a bed of the older AA Control My Bed 4.0.5
and Tempur Relax Control 2.2.0 reports: two to four motors and no bed timer. Its
overload report while Head and Back rise together is synthetic.

The byte layout and motor selectors come from the app parsers. Speed, travel,
starting extensions, notification cadence and timer response latency are synthetic.
Tempur rests after a sample period without refresh. FE 00 is only a wake command.
"""

from __future__ import annotations

import asyncio
from itertools import combinations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_SUFFIX = "-338a-1024-8a49-009c0215f78a"
_CONTROL = "99fa0002" + _SUFFIX
_ERROR = "99fa0003" + _SUFFIX
_MASK = "99fa0029" + _SUFFIX
_DETECT_MASK = "99fa002a" + _SUFFIX
_TIMER = "99fa0051" + _SUFFIX
_NAME = "00002a00-0000-1000-8000-00805f9b34fb"
# Mask bits 3..7 select BASE, FEET, HEAD, LEGS, BACK in reference UUID order.
_REFERENCES = tuple(f"99fa002{i}{_SUFFIX}" for i in range(4, 9))
_MOTORS = (2, 1, 0, 3, 4)  # opcode pairs 02/03 .. 0a/0b
# Same-direction pairs of the AA Control My Bed 4.0.5 report, by reference index.
_PAIRS = {
    0x33: (2, 4), 0x32: (2, 3), 0x29: (1, 2), 0x2B: (1, 4), 0x2A: (1, 3),
    0x2D: (2, 4), 0x2C: (2, 3), 0x20: (1, 2), 0x22: (1, 4), 0x21: (1, 3),
}
_PAIRS_UP = frozenset({0x33, 0x32, 0x29, 0x2B, 0x2A})
_OVERLOAD, _NO_FAULT = b"\x01\x00\x29", b"\x01\x00\x00"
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

    def __init__(self, variant: str | None, mask: int | None = None) -> None:
        self.variant = variant
        self.current = variant == "bed_control_6_2"
        self.older = mask is not None and not self.current
        self.detect_mask = 0
        self.mask = {
            "bed_control": 0xF8,
            "aa_control_my_bed": 0xC0,
            "carpe_diem": 0xC0,
            "tempur_relax": 0xF8,
        }.get(variant or "", 0) if mask is None else mask
        self.positions = {i: 150 for i in range(5) if self.mask & (8 << i)}
        self.memories = [dict.fromkeys(self.positions, n) for n in (75, 125, 225, 300)]
        self.targets: dict[int, int] = {}
        self.origin: dict[int, int] = {}
        self.started = 0
        self.opcode: int | None = None
        self.tick: asyncio.TimerHandle | None = None
        self.idle: asyncio.TimerHandle | None = None
        self.lost_moving = False
        self.overloaded = False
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
        if (self.variant == "tempur_relax" or self.current) and opcode != 0xFF:
            self.idle = asyncio.get_running_loop().call_later(
                _PERIOD_MS / 1000, self._rest, now + _PERIOD_MS, notify
            )
        if opcode == self.opcode:
            return  # Refresh continues the current motion without resetting its clock.
        self._rest(now, notify)
        if self.older:
            if self.overloaded:
                notify(_ERROR, _NO_FAULT)
            if overloaded := opcode == 0x33:
                notify(_ERROR, _OVERLOAD)
            self.overloaded = overloaded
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
        elif opcode in _PAIRS:
            top = _TOP if opcode in _PAIRS_UP else 0
            self.targets = {axis: top for axis in _PAIRS[opcode] if axis in self.positions}
        self._sample(now, notify)

    def _program_timer(self, data: bytes, notify: Notify) -> None:
        """Stage the event until the app sends recurrence and commit (C14–C16)."""
        if data == b"\x40" and (self.current or self.variant in {"aa_control_my_bed", "tempur_relax"}):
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
                _MASK: bytes([self.mask & ~self.detect_mask]),
                _DETECT_MASK: bytes([self.detect_mask]),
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
                if (
                    opcode in _RECALL or opcode <= 11 or opcode in _PAIRS
                    or 0x34 <= opcode <= 0x37 or opcode == 0xFF
                ):
                    self._drive(opcode, now_ms, notify)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            (self.variant == "bed_control" or self.current)
            and self.lost_moving
            and declared
            and name == "fault:link_loss"
            and (error, detail) == _NO_LINK
        ):
            return "The LINAK back hold loses its link before the next refresh and release"
        if (
            (self.variant is None or self.older and not self.mask)
            and name in {"memory_recall_1", "memory_program_1"}
            and error == "ValueError"
            and detail == "Linak memory 1 is not available"
        ):
            return "Standard receiver has no memory slots"
        if self.current:
            if not self.mask and name in {"memory_recall_1", "memory_program_1", "recall_memory_1"} and error == "ValueError":
                return "Standard receiver has no memory slots"
            if error == "ServiceValidationError" and detail.endswith("does not support the selected motor sections."):
                return "This receiver does not report or declare the requested axis"
        if self.older and detail.endswith("does not support the selected motor section."):
            return "Tempur Relax Control 2.2.0 moves only back and legs"
        if self.older and detail.endswith((
            "has no alarm.", "does not support hardware alarms.",
            "does not support clearing hardware alarms.",
        )):
            return "The older apps know no bed timer, and this receiver has none"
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
    mask = route.receiver_options.get("mask")
    bed = Linak(route.variant, mask)
    if bed.current:
        bed.detect_mask = route.receiver_options.get("detect_mask", 0)
        extra = {}
        if route.receiver_options.get("alarm"):
            for name, weekdays in (("daily", list(range(7))), ("once", [])):
                extra[f"probe:alarm_{name}"] = method("configure_alarm", {"alarm": {
                    "enabled": True, "hour": 3, "minute": 0, "weekdays": weekdays,
                    "wake_action": "memory_1", "massage": True, "confirm_custom_position": True,
                    "reference_time": "local_start", "record_identity": None,
                }})
            extra["probe:alarm_off"] = method("configure_alarm", {"alarm": {
                "enabled": False, "hour": 0, "minute": 0, "weekdays": [],
                "wake_action": "none", "reference_time": "local_start", "record_identity": None,
            }})
        loss = bool(route.receiver_options.get("link_loss"))
        if loss:
            extra["fault:link_loss"] = method("move_back_up")
            extra["fault:recovered"] = method("move_back_down")
        return Recipe(bed, extra=extra, lease_control="all_up", loss_after_ms=275 if loss else None)
    if route.variant == "aa_control_my_bed" and mask is not None:
        axes = ("head", "back", "legs", "feet")
        return Recipe(bed, extra={
            f"pair:{first}_{second}_{'up' if up else 'down'}": method(
                "move_simultaneously", first, up, second, up,
            )
            for first, second in combinations(axes, 2) if (first, second) != ("back", "legs")
            for up in (True, False)
        })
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
