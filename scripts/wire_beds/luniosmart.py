"""Lunio Smart+ 1.0.4 (10400), P1, AUDIT001 A001/A004 and focused receive cases.

The six routes, key sequence, calendar and Cat1/sub3 raw angles come from
the report. Properties, initial angles, travel of one count per 500 ms,
fragmentation, report timing and link loss are synthetic. No query ACK or
preset target is inferred. HA exposes these angles only in diagnostics.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import method

from . import Notify, Recipe, Route, gatt_properties

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITERS = {
    _NORDIC: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "0000fee9-0000-1000-8000-00805f9b34fb": "d44bc439-abfd-45a2-b575-925416129600",
    "0000fee9-0000-1000-8000-00805f9b34bb": "d44bc439-abfd-45a2-b575-925416129622",
    "0000ffe0-0000-1000-8000-00805f9b34fb": "0000ffe2-0000-1000-8000-00805f9b34fb",
    "0000fff0-0000-1000-8000-00805f9b34fb": "0000fff2-0000-1000-8000-00805f9b34fb",
    "0000e0ff-3c17-d293-8e48-14fe2e4da212": "00000002-3c17-d293-8e48-14fe2e4da212",
}
_DIRECTIONS = {0x24: (1, 1), 0x25: (1, -1), 0x26: (2, 1), 0x27: (2, -1)}
_TAPS = {0x31, 0x2E, 0x2B, 0x45, 0x46}
_RELEASE = 0x6E


class LunioSmart:
    loss_deadline_ms = 849  # Seven delivered refreshes, then the release delay.

    def __init__(self, tx: str, rx: str | None, query: bytes) -> None:
        self.tx, self.rx, self.query = tx, rx, query
        self.subscribed = self.queried = self.fragment = False
        self.clock: datetime | None = None
        self.active: int | None = None
        self.lost_held = False
        self.angles = {1: 67, 2: 47}
        self.sample_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_held = self.active == 0x24
            self.active = self.clock = None
            self.subscribed = self.queried = self.fragment = False
        elif (
            action == "subscribe"
            and self.rx
            and uuid == self.rx.rsplit("/", 1)[-1].lower()
            and not self.subscribed
        ):
            self.subscribed = self.fragment = True
            notify(self.rx, b"\x6e\x20")
        elif action == "before":
            self._released()
            if self.clock is None:
                raise ValueError("Incomplete Lunio Smart+ startup")
            if self.rx and self.fragment:
                # E-DEFRAMER: finish the white LED frame and coalesce a leg sample.
                leg = bytes.fromhex("6e200a0103030263") + bytes((self.angles[2],))
                notify(self.rx, bytes.fromhex("0903010200019e") + leg + bytes((sum(leg) & 255,)))
                self.fragment = False
        elif action == "write" and uuid == self.tx and (self.rx is None or self.subscribed):
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected Lunio Smart+ {action} on {uuid}")
        return b""

    def _released(self) -> None:
        if self.active is not None:
            raise ValueError("Lunio Smart+ key was not released")

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if not self.queried:
            if data != self.query:
                raise ValueError("Wrong Lunio Smart+ startup query")
            self.queried = True
            return
        if not data or sum(data[:-1]) & 255 != data[-1]:
            raise ValueError("Invalid Lunio Smart+ checksum")
        if self.clock is None:
            if len(data) != 13 or data[:6] != bytes.fromhex("6e200d080301"):
                raise ValueError("Missing Lunio Smart+ calendar")
            year, month, day, hour, minute, second = data[6:12]
            self.clock = datetime(1970 + year, month, day, hour, minute, second)
            return
        if len(data) != 5 or data[:3] != b"\x6e\x01\x00":
            raise ValueError("Invalid Lunio Smart+ key frame")
        key = data[3]
        if key == _RELEASE:
            self.active = None
        elif key in _TAPS:
            self._released()
            self.active = key
        elif key in _DIRECTIONS:
            axis, direction = _DIRECTIONS[key]
            if self.active == key:
                steps = (now_ms - self.sample_ms) // 500
                if not steps:
                    return
                self.sample_ms += 500 * steps
                self.angles[axis] = min(255, max(0, self.angles[axis] + steps * direction))
            else:
                self._released()
                self.active = key
                self.sample_ms = now_ms
            if self.rx:
                frame = bytes.fromhex("6e200a010302") + bytes((axis, 255, self.angles[axis]))
                notify(self.rx, frame + bytes((sum(frame) & 255,)))
        else:
            raise ValueError(f"Unknown Lunio Smart+ key {key:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_held
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Lunio Smart+ physical session changed"
        ):
            return "The link was dropped while head-up was held. Cleanup cannot use a new link."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "luniosmart" or route.variant not in (None, "auto"):
        return None
    tx = rx = None
    query = b""
    # A004: last service controls the query, even when it has no writer.
    for service, chars in route.layout.get("services", {}).items():
        if (writer := _WRITERS.get(service.lower())) is None:
            continue
        query = b"\x00" if service.lower() == _NORDIC else bytes.fromhex("6e02010071")
        for char in chars:
            flags = gatt_properties(route.layout, char)
            if tx is None and char.lower() == writer and "write" in flags:
                tx = writer
            if rx is None and "notify" in flags:
                rx = route.notification_target(service, char)
    if tx is None:
        return None
    extra = {}
    if route.receiver_options.get("link_loss"):
        extra = {
            "fault:link_loss": method("hold_control", "head_up", 1000),
            "recovered:foot_down": method("move_legs_down"),
        }
    return Recipe(
        LunioSmart(tx, rx, query),
        observe_after_notify=("observations",),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=650 if extra else None,
    )
