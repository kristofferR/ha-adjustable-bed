"""Shuda 1.0.6 (19), P1, from the accepted queue A45 report.

Clock, keys, alarm settings and numbered queries follow ANALYSIS.md and the
corrections accepted in FINAL-SCOPE.md. Initial slot 1 is the legacy empty
fixture, and the weekday slot 2 is a report vector. Query delivery at write
completion, stored fields, and the transport fault are synthetic. The active
key tracks the current gesture. There are no position or command ACK reports.
"""

from __future__ import annotations

from datetime import datetime

from ..wire_calls import method, steps, stop
from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

_QUERY_SLOTS = {b"\x00\xc0": 1, b"\x00\xd0": 2, b"\x00\xe0": 3}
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
    loss_deadline_ms = 7  # Synthetic ATT completion boundary.

    def __init__(self) -> None:
        self.clock: datetime | None = None
        self.active_key: str | None = None
        self.subscribed = False
        self._alarms = {
            1: bytes.fromhex("A5 0C 00 00 00 00 00 00 00 00"),
            2: bytes.fromhex("A5 0D 00 FF BE 01 16 05 00 01"),
            # SHUDA-002: this slot can be queried after a report is persisted.
            3: bytes.fromhex("A5 0E 00 00 41 05 16 05 00 00"),
        }

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.active_key is not None:
                raise ValueError("Shuda key crossed a command boundary without STOP")
            return b""
        if action in {"subscribe", "unsubscribe"} and uuid == NOTIFY:
            self.subscribed = action == "subscribe"
            return b""
        if action == "disconnect":
            self.active_key = None
            self.subscribed = False
            return b""
        if action != "write" or uuid != WRITE or not self.subscribed:
            raise ValueError(f"unexpected Shuda GATT operation {action} on {uuid}")
        if data in _QUERY_SLOTS:
            notify(NOTIFY, self._alarms[_QUERY_SLOTS[data]])
        elif data[:2] == b"\x05\x02" and data[-1:] == b"\x00" and data[2:-1] in _KEYS:
            self.active_key = _KEYS[data[2:-1]]
        elif len(data) == 9 and data[0] == 7:
            self._setting(data)
        else:
            raise ValueError(f"invalid Shuda frame {data.hex()}")
        return b""

    def _setting(self, body: bytes) -> None:
        """The clock and alarms come without the 05 02 head of a key."""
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
            slot not in self._alarms
            or mode not in (1, 5, 9)
            or hour >= 24
            or minute >= 60
            or reserved
            or enabled not in (0, 1)
            or tail
        ):
            raise ValueError(f"invalid Shuda alarm setup {body.hex()}")
        report = self._alarms[slot]
        self._alarms[slot] = report[:4] + bytes((week, mode, hour, minute, report[8], enabled))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The synthetic link drops before the first ATT write reaches the receiver."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "shuda" or route.variant not in (None, "auto"):
        return None
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    if (
        WRITE not in chars
        or NOTIFY not in chars
        or "write" not in props.get(WRITE, ())
        or not {"notify", "indicate"}.intersection(props.get(NOTIFY, ()))
    ):
        return None
    return Recipe(
        Shuda(),
        renew=(1250, 750),
        extra={
            "fault:link_loss": method("move_back_up"),
            "after_reconnect:refresh": method("refresh_alarms"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
            **({
                "stop_during_save": stop(method("program_memory", 1), scheduled=True, after_s=1),
            } if route.sid == "shuda" else {}),
        },
        loss_after_ms=3,
    )
