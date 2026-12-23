"""INNOVA Sleep System 1.0.3 (3), all eight bed types.

The app reads nothing back but the stored alarm, so that is all this bed reports.
"""

from datetime import datetime

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_SERVICE = "0000fe60-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fe61-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fe62-0000-1000-8000-00805f9b34fb"
_SETTINGS = 0x8000
_MASSAGE = {0x1011, 0x1012, 0x1013, 0x1018, 0x1019, 0x101C}
_MOVES = {
    "M5W": range(0x1001, 0x1005),
    "M7W": range(0x1001, 0x1009),
    "M7V": (0x1001, 0x1002, 0x1003, 0x1004, 0x1007, 0x1008),
    "M9W": (0x1001, 0x1002, 0x1003, 0x1004, 0x1007, 0x1008),
    "M9P": range(0x1001, 0x1007),
    "M9I": (0x1001, 0x1002, 0x1003, 0x1004, 0x1007, 0x1008),
    "M9LR": (0x1001, 0x1002, 0x1003, 0x1004, 0x1007, 0x1008),
    "M9RB": range(0x1001, 0x1005),  # Its panel keys have no control.
}


def _sealed(body: bytes) -> bytes:
    return body + bytes((~sum(body) & 0xFF,))


class Bed:
    loss_deadline_ms = 200
    loss_write_count = 2

    def __init__(self, model: str) -> None:
        self.recall = {0x1020, 0x1024, 0x1025} | ({0x1022} if model == "M5W" else set())
        self.long = {*_MOVES[model], 0x1026, 0x1030}
        self.short = {_SETTINGS, *_MASSAGE, *self.recall, *(0x8000 + key for key in self.recall)}
        self.held: int | None = None
        self.last_ms = 0
        self.stops: list[int] = []  # When each STOP the released key still owes is due.
        self.counter = 0
        self.alarm = bytes((7, 30, 0xBE, 0x31))
        self.clock: datetime | None = None
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
        elif action == "disconnect":
            self.held, self.stops, self.subscribed = None, [], False
        elif action == "before":
            if self.held is not None or self.stops:
                raise ValueError("A key ended without all its STOP frames")
        elif action == "write" and uuid == _WRITE and self.subscribed:
            self._frame(data, now_ms, notify)
        else:
            raise ValueError(f"The app does not {action} {uuid}")
        return b""

    def _frame(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if (
            data[:4] != bytes.fromhex("a55a0101")
            or data[4] != len(data) - 5
            or data != _sealed(data[:-1])
        ):
            raise ValueError(f"Invalid frame {data.hex()}")
        opcode, rest = int.from_bytes(data[5:7], "big"), data[7:-1]
        if opcode >> 8 == 0x60:
            self._settings(opcode, rest, notify)
        elif len(rest) != 1:
            raise ValueError("A key has one counter byte")
        else:
            # A dropped frame still takes a number, so a small gap is fine.
            if (rest[0] - self.counter) & 0xFF > 4:
                raise ValueError(f"Counter {rest[0]} does not follow {self.counter}")
            self.counter = (rest[0] + 1) & 0xFF
            self._key(opcode, now_ms)

    def _settings(self, opcode: int, rest: bytes, notify: Notify) -> None:
        if self.held is not None or self.stops:
            raise ValueError("The alarm page is closed while a key is held")
        if rest[-1]:
            raise ValueError("Alarm and clock data ends with zero")
        if opcode == 0x6000 and len(rest) == 1:
            notify(_NOTIFY, _sealed(bytes.fromhex("a55a0101086001") + self.alarm + b"\0"))
        elif opcode == 0x6001 and len(rest) == 5:
            hour, minute, repeat, wake = rest[:4]
            if hour > 23 or minute > 59 or bool(repeat) != bool(wake):
                raise ValueError("The app cannot store this alarm")
            self.alarm = rest[:4]
        elif opcode == 0x6002 and len(rest) == 8:
            year, month, weekday, day, hour, minute, second, _ = rest
            clock = datetime(1900 + year, month, day, hour, minute, second)
            if clock.isoweekday() % 7 != weekday:
                raise ValueError("Wrong weekday")
            self.clock = clock
        else:
            raise ValueError("Unknown alarm frame")

    def _key(self, opcode: int, now_ms: int) -> None:
        if opcode == 0:
            if self.held is not None:
                copies = 2 if self.held in self.long else 1
                self.stops = [now_ms] * copies + [now_ms + 100] * copies
                if now_ms - self.last_ms > 200:
                    raise ValueError("The release came late")
                self.held = None
            # Two frames sent back to back arrive one write apart.
            if self.stops and not 0 <= now_ms - self.stops.pop(0) <= 20:
                raise ValueError("A STOP frame came at the wrong time")
            return
        if self.stops:
            raise ValueError("A key interrupted the release")
        if opcode not in self.long | self.short:
            raise ValueError(f"This bed type has no key {opcode:04x}")
        if self.held is not None:
            saves = self.held == _SETTINGS and opcode - 0x8000 in self.recall
            if opcode != self.held and not saves:
                raise ValueError("Two keys without a release between them")
            if now_ms - self.last_ms != 100:
                raise ValueError("The hold missed a refresh")
        self.held, self.last_ms = opcode, now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error in ("BedNotConnectedError", "ConnectionError"):
            return "The interrupted key belongs to the lost connection."
        if declared or error != "ServiceValidationError":
            return None
        if detail.startswith("Contract Test Bed does not support ") and detail.endswith((
            "back up.", "back down.", "massage head up.", "massage head down.",
            "massage foot up.", "massage foot down.",
        )):
            return "The M9LR page has a left and a right control instead."
        return None


def _alarm(enabled: bool, wake: str, days: list[int], zone: str | None = None) -> Description:
    return method("configure_alarm", {"alarm": {
        "enabled": enabled, "hour": 8, "minute": 0, "weekdays": days, "wake_action": wake,
        "massage_zone": zone, "confirm_custom_position": True,
        "reference_time": "local_start", "record_identity": None,
    }})


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("product_type")
    if model not in _MOVES or _WRITE not in route.layout["services"].get(_SERVICE, ()):
        return None
    last = "memory_4" if model == "M5W" else "memory_3"
    return Recipe(Bed(model), renew=(1200, 800), stop_ms=2050, loss_after_ms=135, extra={
        "alarm:once": _alarm(True, "memory_2", []),
        "alarm:weekly": _alarm(True, last, [5, 6], "head"),
        "alarm:massage_only": _alarm(True, "none", [0], "both"),
        "alarm:off": _alarm(False, "none", []),
        "fault:link_loss": method("hold_control", "feet_up", 1000),
        "after_reconnect:light": method("lights_toggle"),
    })
