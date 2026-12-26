"""AHB MyBed 1.0.1. A base with synthetic counts and levels, and a pump that takes time to run."""

from __future__ import annotations

from struct import pack

from scripts.wire_calls import set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("ahb_mybed", "ahb_mybed_pump")
_SIG = "-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe9" + _SIG
_STATUS = "0000ffe4" + _SIG
_PUMP = "0000ffe1" + _SIG


class Receiver:
    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error in ("BedNotConnectedError", "ConnectionError"):
            return "The interrupted command belongs to the lost connection."
        if error == "ServiceValidationError" and "does not support" in detail and not declared:
            return "The app has no such control for this device."
        return None


class Base(Receiver):
    """Sends its 16-byte status after each key and once a client subscribes."""

    def __init__(self) -> None:
        self.positions = [1000, 1000]
        self.levels = [0, 0]
        self.option = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            return b""
        if action == "write" and uuid == _WRITE:
            if len(data) != 8 or data[:3] != bytes.fromhex("e5fe16") or sum(data) % 256 != 255:
                raise ValueError("Invalid MyBed base packet")
            key = int.from_bytes(data[3:7], "little")
            if key in (1, 2, 4, 8):
                axis = int(key >= 4)
                self.positions[axis] = max(0, self.positions[axis] + (25 if key in (1, 4) else -25))
            elif key in (0x800, 0x800000, 0x400, 0x1000000):
                zone = int(key in (0x400, 0x1000000))
                step = 1 if key in (0x800, 0x400) else -1
                self.levels[zone] = min(6, max(0, self.levels[zone] + step))
            elif key == 0x100:
                level = {0: 1, 1: 3, 3: 6}.get(self.levels[0], 0)
                self.levels = [level, level]
            elif key == 0x200:
                self.option = (self.option + 1) % 4
            elif key == 0x8000000:
                self.positions = [0, 0]
            elif key not in (0, 0x1000, 0x2000, 0x4000):
                raise ValueError("The app sends no such base key")
        elif action != "subscribe" or uuid != _STATUS:
            raise ValueError(f"Unexpected base operation {action} {uuid}")
        notify(
            _STATUS,
            pack(
                "<3xHHBBiBBx", *self.positions, *self.levels, self.option * 600,
                int(any(self.levels)), self.option,
            ),
        )
        return b""


class Pump(Receiver):
    """Reports in two pieces and moves its pressure by two each time it is written to."""

    def __init__(self) -> None:
        self.pressure = [20, 30]
        self.target = [20, 30]

    def report(self, notify: Notify) -> None:
        state = 0
        for side, (pressure, target) in enumerate(zip(self.pressure, self.target, strict=True)):
            if pressure != target:
                state |= 0x100 << side | (1 if target > pressure else 2)
                self.pressure[side] += 2 if target > pressure else -2
        fields = zip(self.target, self.pressure, strict=True)
        sides = "".join(f"{target:03d}{pressure:03d}" for target, pressure in fields)
        text = f"EX{sides}{state:04x}".encode("ascii")
        notify(_PUMP, text[:11])
        notify(_PUMP, text[11:])

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            return b""
        if uuid != _PUMP or action not in ("subscribe", "write"):
            raise ValueError(f"Unexpected pump operation {action} {uuid}")
        if action == "write":
            side = b"LR".index(data[1:2])
            if data[:1] != b"S" or data[-1:] != b"\n":
                raise ValueError("Invalid pump frame")
            if data[2:3] == b"9" and len(data) == 4:
                self.target[side] = self.pressure[side]
            elif data[2:3] == b"b" and len(data) == 7 and int(data[3:6]) in range(0, 41, 2):
                self.target[side] = int(data[3:6])
            else:
                raise ValueError("The app sends no such pump command")
        self.report(notify)
        return b""


def build(route: Route) -> Recipe:
    if route.bed_type == "ahb_mybed":
        return Recipe(Base())
    return Recipe(
        Pump(),
        finite=FiniteProbe(set_value("number", "ahb_mybed_left_firmness", 40), 9, 4),
        extra={
            "left:plush": set_value("number", "ahb_mybed_left_firmness", 0),
            "right:firm": set_value("number", "ahb_mybed_right_firmness", 40),
            "left:retarget": steps(
                set_value("number", "ahb_mybed_left_firmness", 40),
                set_value("number", "ahb_mybed_left_firmness", 6),
            ),
            "both": steps(
                set_value("number", "ahb_mybed_left_firmness", 10),
                set_value("number", "ahb_mybed_right_firmness", 12),
            ),
        },
    )
