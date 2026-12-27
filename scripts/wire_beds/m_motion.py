"""M-Motion Bed 1.0.1 (1), all four motor pages.

The app reads nothing back but the stored alarm, so that is all this bed reports.
"""

from datetime import datetime

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_SERVICE = "0000fe60-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fe61-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fe62-0000-1000-8000-00805f9b34fb"
_SET = 0x8000
_RECALL = range(0x1020, 0x1026)
_OTHER = {0x1011, 0x1012, 0x1013, 0x1018, 0x1019, 0x101C, 0x1026, 0x1030}
_BACK, _FOOT, _HEAD = (0x1001, 0x1002), (0x1003, 0x1004), (0x1005, 0x1006)
_MOVES = {
    "1": _BACK,
    "2": (*_BACK, *_FOOT, 0x100B, 0x100C),
    "3": (*_BACK, *_FOOT, *_HEAD),
    "4": (*_BACK, *_FOOT, *_HEAD, 0x1007, 0x1008),
}


def _sealed(body: bytes) -> bytes:
    return body + bytes((~sum(body) & 0xFF,))


class Bed:
    loss_deadline_ms = 400  # The refresh after the link dropped.
    loss_write_count = 2

    def __init__(self, page: str) -> None:
        self.keys = {_SET, *_MOVES[page], *_RECALL, *_OTHER, *(0x8000 + key for key in _RECALL)}
        self.held: bytes | None = None
        self.last_ms = 0
        self.counter = 0
        self.alarm = bytes((7, 30, 0xBE, 0x11))
        self.clock: datetime | None = None
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
        elif action == "disconnect":
            self.held, self.subscribed = None, False
        elif action == "before":
            if self.held is not None:
                raise ValueError("A key ended without its STOP frame")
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
        if self.held == data:  # A held key repeats the frame it started with.
            if now_ms - self.last_ms != 200:
                raise ValueError("The hold missed a refresh")
            self.last_ms = now_ms
            return
        # A frame that was built but never sent still takes a number.
        if (data[-2] - self.counter) & 0xFF > 4:
            raise ValueError(f"Counter {data[-2]} does not follow {self.counter}")
        self.counter = (data[-2] + 1) & 0xFF
        opcode, rest = int.from_bytes(data[5:7], "big"), data[7:-2]
        if opcode >> 8 == 0x60:
            self._settings(opcode, rest, notify)
        elif rest:
            raise ValueError("A key has no data")
        else:
            self._key(opcode, data, now_ms)

    def _settings(self, opcode: int, rest: bytes, notify: Notify) -> None:
        if self.held is not None:
            raise ValueError("The alarm page is closed while a key is held")
        if opcode == 0x6000 and not rest:
            notify(_NOTIFY, _sealed(bytes.fromhex("a55a0101086001") + self.alarm + b"\0"))
        elif opcode == 0x6001 and len(rest) == 4:
            hour, minute, days, action = rest
            weekly = days > 0x80
            if hour > 23 or minute > 59 or action & 0x0F > 6 or action & 0xC0:
                raise ValueError("The app cannot store this alarm")
            # The app's own one-time alarm set on a Saturday names no day. Ours must.
            if not weekly and days.bit_count() != 1 and any(rest) or days == 0x80:
                raise ValueError("A one-time alarm names one day")
            self.alarm = rest
        elif opcode == 0x6002 and len(rest) == 7:
            year, month, weekday, day, hour, minute, second = rest
            clock = datetime(1900 + year, month, day, hour, minute, second)
            if clock.isoweekday() % 7 != weekday:
                raise ValueError("Wrong weekday")
            self.clock = clock
        else:
            raise ValueError("Unknown alarm frame")

    def _key(self, opcode: int, data: bytes, now_ms: int) -> None:
        if opcode == 0:
            # Released at most one refresh after the last frame, then 200 ms to the STOP.
            if self.held is not None and not 200 <= now_ms - self.last_ms <= 400:
                raise ValueError("A STOP frame came at the wrong time")
            self.held = None
            return
        if opcode not in self.keys:
            raise ValueError(f"This page has no key {opcode:04x}")
        if self.held is not None:
            held = int.from_bytes(self.held[5:7], "big")
            if held != _SET or opcode - 0x8000 not in _RECALL or now_ms - self.last_ms != 200:
                raise ValueError("Two keys without a release between them")
        self.held, self.last_ms = data, now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error in ("BedNotConnectedError", "ConnectionError"):
            return "The interrupted key belongs to the lost connection."
        if (
            not declared and error == "ServiceValidationError"
            and detail in ("Contract Test Bed does not support feet up.",
                           "Contract Test Bed does not support feet down.")
        ):
            return "The 1 Motor page moves only the back."
        return None


def _alarm(enabled: bool, wake: str, days: list[int], zone: str | None = None) -> Description:
    return method("configure_alarm", {"alarm": {
        "enabled": enabled, "hour": 8, "minute": 0, "weekdays": days, "wake_action": wake,
        "massage_zone": zone, "confirm_custom_position": True,
        "reference_time": "local_start", "record_identity": None,
    }})


def build(route: Route) -> Recipe | None:
    page = route.entry_data.get("product_type")
    if page not in _MOVES or _WRITE not in route.layout["services"].get(_SERVICE, ()):
        return None
    return Recipe(Bed(page), renew=(1200, 800), stop_ms=2050, loss_after_ms=235, extra={
        "alarm:once": _alarm(True, "memory_3", []),
        "alarm:weekly": _alarm(True, "tv", [5, 6], "head"),
        "alarm:massage_only": _alarm(True, "none", [0], "both"),
        "alarm:nothing": _alarm(True, "none", []),
        "alarm:off": _alarm(False, "none", []),
        "fault:link_loss": method("hold_control", "back_up", 1000),
        "after_reconnect:light": method("lights_toggle"),
    })
