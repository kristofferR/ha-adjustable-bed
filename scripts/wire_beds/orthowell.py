"""Ortho-Well 2.0.151 and OrthoWell Smart 3.0.7: one air pump, two dialects.

Only the lines, replies and state fields are the apps' own. The travel of five
units a second, the report interval and what a stop does are simulated.
"""

from __future__ import annotations

import asyncio
import re

from scripts.wire_calls import press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("ortho_well", "orthowell_smart")
_WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe2-0000-1000-8000-00805f9b34fb"
_UNIT_MS = 200
_REPORT_MS = 500
_LETTERS = re.compile(rb"S([LR])(?:([234])|b(\d{3}))\n")
_CHANNELS = re.compile(rb"C>(?:TPCH>([01])|SETP>([01])>(0|[1-9]\d?))\n")


class Pump:
    """Both chambers, of which one moves at a time towards its target."""

    reports = _WRITE

    def __init__(self) -> None:
        self.pressure = [30, 20]
        self.moving: tuple[int, int] | None = None
        self.moved_ms = 0
        self.timer: asyncio.TimerHandle | None = None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error in ("BedNotConnectedError", "ConnectionError"):
            return "The interrupted command belongs to the lost connection."
        if error == "ServiceValidationError" and "does not support" in detail and not declared:
            return "The apps have no such control for an air mattress."
        return None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.quiet()
        elif action == "write" and uuid == _WRITE:
            self.advance(now_ms)
            self.command(data, now_ms, notify)
        elif action != "before" and (action, uuid) != ("subscribe", self.reports):
            raise ValueError(f"Unexpected pump operation {action} {uuid}")
        return b""

    def command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        raise NotImplementedError

    def quiet(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def advance(self, now_ms: int) -> None:
        if self.moving is None:
            return
        chamber, target = self.moving
        units = (now_ms - self.moved_ms) // _UNIT_MS
        self.moved_ms += units * _UNIT_MS
        distance = target - self.pressure[chamber]
        self.pressure[chamber] += max(-units, min(units, distance))
        if self.pressure[chamber] == target:
            self.moving = None

    def move(self, chamber: int, target: int, now_ms: int) -> None:
        if not 0 <= target <= 60:
            raise ValueError("The pump's scale ends at 60")
        self.moving, self.moved_ms = (chamber, target), now_ms


class LetterPump(Pump):
    """A DG- pump. It answers a stop and reports on its own while it moves."""

    def command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == b"S2\n":
            self.moving = None
            return
        if (match := _LETTERS.fullmatch(data)) is None:
            raise ValueError(f"The apps send no such line {data!r}")
        chamber = b"LR".index(match[1])
        self.quiet()
        if match[3]:
            self.move(chamber, int(match[3]), now_ms)
        elif match[2] == b"2":
            if self.moving is not None and self.moving[0] == chamber:
                self.moving = None
        else:
            self.move(chamber, 60 if match[2] == b"3" else 0, now_ms)
        self.report(now_ms, notify)

    def report(self, now_ms: int, notify: Notify) -> None:
        self.advance(now_ms)
        left, right = self.pressure
        state = 1 if self.moving else 0
        notify(_WRITE, f"EX000{left:03d}000{right:03d}00{state:02d}\n".encode())
        self.timer = None
        if self.moving:
            self.timer = asyncio.get_running_loop().call_later(
                _REPORT_MS / 1000, self.report, now_ms + _REPORT_MS, notify
            )


class ChannelPump(Pump):
    """A DG+ pump. It reports only when asked, and here in two notifications."""

    reports = _NOTIFY

    def command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == b"R>SP\n":
            left, right = self.pressure
            flags = 1 << self.moving[0] if self.moving else 0
            line = f"RET>SP>00{flags:02X}00{left:02X}{right:02X}\n".encode()
            notify(_NOTIFY, line[:9])
            notify(_NOTIFY, line[9:])
        elif (match := _CHANNELS.fullmatch(data)) is None:
            raise ValueError(f"The app sends no such line {data!r}")
        elif match[2]:
            self.move(int(match[2]), int(match[3]), now_ms)


def build(route: Route) -> Recipe:
    if route.bed_type == "ortho_well":
        return Recipe(
            LetterPump(),
            connect=("async_on_connect", "async_after_connect"),
            lease_control="lower_shoulder",
            stop_ms=1375,
            extra={
                "shoulder:40": set_value("number", "orthowell_shoulder_target", 40),
                "pelvic:0": set_value("number", "orthowell_pelvic_target", 0),
                "pelvic:60": set_value("number", "orthowell_pelvic_target", 60),
                "modes": steps(
                    press("orthowell_sleep"), press("orthowell_save_day"), press("orthowell_day")
                ),
            },
        )
    pump = ChannelPump() if route.variant == "dg_plus" else LetterPump()
    return Recipe(
        pump,
        connect=("async_on_connect", "async_after_connect"),
        finite=FiniteProbe(set_value("number", "orthowell_left_target", 40), 1500, 1375),
        extra={
            "left:0": set_value("number", "orthowell_left_target", 0),
            "right:60": set_value("number", "orthowell_right_target", 60),
            "modes": steps(
                press("orthowell_night"), press("orthowell_save_day"), press("orthowell_day")
            ),
        },
    )
