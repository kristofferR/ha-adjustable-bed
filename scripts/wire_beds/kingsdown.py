"""Kingsdown SleepSmart 1.0.27: the mattress pump and its four base layouts.

The bases answer nothing. The pump's readings, travel time and the services
around each characteristic are synthetic.
"""

from __future__ import annotations

import asyncio

from scripts.wire_calls import method

from . import FiniteProbe, Notify, Recipe, Route

_ANM = "0000ffe9-0000-1000-8000-00805f9b34fb"
_REPLY = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FRAMED = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
_RAW = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_TRAVEL_MS = 2300


class Pump:
    """Grants one side at a time and reports that side's two zones."""

    def __init__(self) -> None:
        self.zones = {2: (25, 30), 3: (35, 40)}
        self.held: int | None = None
        self.run: tuple[tuple[int, int], int] | None = None  # target and start of a change
        self.arrival: asyncio.TimerHandle | None = None
        self.subscribed = False

    def now(self, side: int, now_ms: int) -> tuple[int, int]:
        """The zones of a side, part of the way there while the pump runs."""
        start = self.zones[side]
        if self.run is None or self.held != side:
            return start
        target, began = self.run
        done = min(now_ms - began, _TRAVEL_MS)
        mid, ends = (a + (b - a) * done // _TRAVEL_MS for a, b in zip(start, target, strict=True))
        return mid, ends

    def end(self, zones: tuple[int, int] | None = None) -> None:
        if self.arrival is not None:
            self.arrival.cancel()
        if zones is not None and self.held is not None:
            self.zones[self.held] = zones
        self.held = self.run = self.arrival = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.subscribed = False
            self.end()
            return b""
        if action == "subscribe" and uuid == _REPLY:
            self.subscribed = True
            return b""
        if action != "write" or uuid != _ANM or not self.subscribed:
            raise ValueError("Unexpected pump operation")
        if (
            len(data) != 10
            or data[:2] != b"\x55\x04"
            or data[-1] != 0xAA
            or sum(data[:8]) % 256 != data[8]
            or data[5:7] != bytes(2)
            or data[7] not in (2, 3)
        ):
            raise ValueError("Invalid pump frame")
        op, mid, ends, side = data[2], data[3], data[4], data[7]

        def reply(code: int, values: bytes = bytes(4)) -> None:
            body = bytes((0x55, 0x04, code)) + values + bytes((side,))
            notify(_REPLY, body + bytes((sum(body) % 256, 0xAA)))

        if op != 3 and (mid or ends):
            raise ValueError("Only a target frame carries levels")
        if op == 0x83:
            levels = bytes(self.now(side, now_ms))
            reply(op, levels + bytes(2) if side == 2 else bytes(2) + levels)
        elif op == 0x69:
            if self.held not in (None, side):
                reply(0x88)
                return b""
            self.held = side
            reply(op)
        elif op == 4:
            if self.held == side:
                self.end(self.now(side, now_ms))
        elif op == 3:
            if self.held != side or self.run is not None:
                raise ValueError("Targets need this side's own reservation")
            if not (5 <= mid <= 50 and 5 <= ends <= 50):
                raise ValueError("Target outside the app's range")
            self.run = (mid, ends), now_ms

            def arrive() -> None:
                self.end((mid, ends))
                reply(0x85)

            self.arrival = asyncio.get_running_loop().call_later(_TRAVEL_MS / 1000, arrive)
        else:
            raise ValueError("Unknown pump operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


_MOVES = {
    "reverie": ({"550154", "550356", "550257", "550451"}, "55ffaa"),
    "epitome": ({"24", "25", "26", "27", "3f", "40"}, "6e"),
}
_MOVES["body_motion"] = _MOVES["lifted"] = _MOVES["reverie"]
_TAPS = {
    "reverie": {
        "550550", "551540", "551643", "551144", "551247", "551346", "551441",
        "552174", "552277", "552376", "552471", "554114", "554217", "554316", "554411", "553560",
        *(f"5553{level:02x}{0x06 ^ level:02x}" for level in range(11)),
        *(f"5554{level:02x}{0x01 ^ level:02x}" for level in range(11)),
    },
    "epitome": {
        "31", "45", "46", "69", "59", "65", "2e", "2b", "58", "64", "3c", "4c", "4e", "5f", "48",
    },
    "body_motion": {"550550", "555b0e"},
    "lifted": {"550550", "555b0e"},
}


_ABSENT = {
    "preset_zero_g", "preset_anti_snore", "preset_tv", "massage_mode_step",
    "memory_recall_1", "memory_program_1",
}


class Base:
    def __init__(self, variant: str) -> None:
        self.variant = variant
        self.uuid = _RAW if variant == "epitome" else _FRAMED
        self.moves, self.stop = _MOVES[variant]
        self.moving: tuple[str, int] | None = None
        self.last = ""

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before" and self.moving:
            raise ValueError("Missing release")
        if action == "disconnect":
            self.moving = None
        if action in ("before", "disconnect"):
            return b""
        if action != "write" or uuid != self.uuid:
            raise ValueError("The app only writes this base's control characteristic")
        frame, last, self.last = data.hex(), self.last, data.hex()
        if frame in self.moves:
            if self.moving is not None and (
                self.variant == "reverie" or self.moving[0] != frame or now_ms - self.moving[1] < 500
            ):
                raise ValueError("A held direction repeats every 500 ms, never on the Reverie screen")
            self.moving = frame, now_ms
        elif frame == self.stop:
            self.moving = None
        elif frame not in _TAPS[self.variant]:
            raise ValueError("Unknown key for this base")
        elif self.variant != "reverie" and last != self.stop:
            raise ValueError("A ZedBed screen releases the motors before each tap")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.variant in ("body_motion", "lifted") and not declared and name in _ABSENT:
            return "The Body Motion and Lifted screens have motors, Flat and a light only."
        return None


def build(route: Route) -> Recipe | None:
    if route.variant == "pump":
        return Recipe(
            Pump(),
            finite=FiniteProbe(method("set_pressures", "right", 29, None), 400, 200),
            extra={
                "both:left": method("set_pressures", "left", 22, 37),
                "both:right": method("set_pressures", "right", 33, 42),
            },
        )
    if route.variant in _MOVES:
        return Recipe(Base(route.variant), lease_control="head_up", renew=(1200, 800))
    return None
