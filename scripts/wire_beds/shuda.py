"""Shuda 1.0.6 (19), P1, from the accepted queue A45 report.

Clock, keys, alarm settings and numbered queries follow ANALYSIS.md. Initial
slots are the report's empty-enabled slot 1 and weekday slot 2 parser vectors.
Query delivery after a completed write and retention of opaque report bytes are
synthetic. The active key only tracks which gesture STOP releases. No position,
light, clock, motion or command acknowledgment reports are evidenced. The app's
conditional slot 3 continuation has no ordinary editor or hardware confirmation.
"""

from __future__ import annotations

from datetime import datetime

from . import Notify, Recipe, Route

WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

_QUERY_SLOTS = {b"\x00\xc0": 1, b"\x00\xd0": 2}
_KEYS = {
    bytes.fromhex("00 00 00 00"): None,
    bytes.fromhex("00 00 00 01"): "head_up",
    bytes.fromhex("00 00 00 02"): "head_down",
    bytes.fromhex("00 00 00 04"): "feet_up",
    bytes.fromhex("00 00 00 08"): "feet_down",
    bytes.fromhex("08 00 00 00"): "flat",
    bytes.fromhex("00 00 10 00"): "zero_g",
    bytes.fromhex("00 01 00 00"): "memory_1",
    bytes.fromhex("00 00 40 00"): "tv",
    bytes.fromhex("00 02 00 00"): "light",
}


class Shuda:
    def __init__(self) -> None:
        self.clock: datetime | None = None
        self.active_key: str | None = None
        self._alarms = {
            1: bytes.fromhex("A5 0C 00 00 00 00 00 00 00 01"),
            2: bytes.fromhex("A5 0D 00 FF BE 01 16 05 00 01"),
        }

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before" or (action == "subscribe" and uuid == NOTIFY):
            return b""
        if action == "disconnect":
            self.active_key = None
            return b""
        if action != "write" or uuid != WRITE:
            raise ValueError(f"unexpected Shuda GATT operation {action} on {uuid}")
        if data in _QUERY_SLOTS:
            notify(NOTIFY, self._alarms[_QUERY_SLOTS[data]])
        elif data[:2] == b"\x05\x02" and data[-1:] == b"\x00":
            self._apply(data[2:-1])
        else:
            raise ValueError(f"invalid Shuda frame {data.hex()}")
        return b""

    def _apply(self, body: bytes) -> None:
        if body in _KEYS:
            self.active_key = _KEYS[body]
            return
        if len(body) != 9 or body[0] != 7:
            raise ValueError(f"unknown Shuda command {body.hex()}")
        if body[1] == 4:
            year, month, day, weekday, hour, minute, second = body[2:]
            clock = datetime(2000 + year, month, day, hour, minute, second)
            if clock.isoweekday() != weekday:
                raise ValueError("Shuda clock requires the local date's ISO weekday")
            self.clock = clock
            return
        slot = body[1] - 4
        week, mode, hour, minute, reserved, enabled, tail = body[2:]
        if (
            slot not in self._alarms or mode not in (1, 5, 9) or hour >= 24 or minute >= 60
            or reserved or enabled not in (0, 1) or tail
        ):
            raise ValueError(f"invalid Shuda alarm setup {body.hex()}")
        report = self._alarms[slot]
        self._alarms[slot] = report[:4] + bytes((week, mode, hour, minute, report[8], enabled))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "shuda" or route.variant is not None:
        return None
    return Recipe(Shuda())
