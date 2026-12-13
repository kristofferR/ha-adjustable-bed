"""Lunio Smart+ 1.0.4, frozen vectors and E-GATT/E-A004/E-DEFRAMER.

Use the Cat1 sub3 angle parser and raw positions, without assigning units.
Initial values, one count per 500 ms of travel, sampling on refresh/release
and the fragmented notifications are synthetic. No query reply is assumed.
"""

from __future__ import annotations

from datetime import datetime

from . import Notify, Recipe, Route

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
_PRESETS = {0x31, 0x2E, 0x2B, 0x45, 0x46}
_RELEASE = 0x6E
_ANGLE = bytes.fromhex("6e200a01030201ff44e2")
_BODY = bytes.fromhex("0903010200019e6e200a01030302632f33")


class LunioSmart:
    def __init__(self, tx: str, rx: str | None, query: bytes) -> None:
        self.tx, self.rx, self.query = tx, rx, query
        self.clock: datetime | None = None
        self.active_key: int | None = None
        self._queried = False
        self._angles = {1: 67, 2: 47}
        self._sample_ms = 0
        self._fragment_ms: int | None = None
        self._primed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.rx:
            notify(uuid, b"\x6e\x20")
        elif action == "before":
            self._before(now_ms, notify)
        elif action == "write" and uuid == self.tx:
            previous = self.active_key
            self._write(data)
            if previous in _DIRECTIONS:
                self._move(previous, now_ms, notify)
            elif self.active_key in _DIRECTIONS:
                self._sample_ms = now_ms
        elif action == "disconnect":
            self._check_released()
            self._queried = False
            self._primed = False
            self._fragment_ms = None
            self.clock = None
        else:
            raise ValueError(f"unexpected Lunio Smart+ operation {action} on {uuid}")
        return b""

    def _check_released(self) -> None:
        if self.active_key is not None:
            raise ValueError(f"Lunio Smart+ key {self.active_key:02x} was not released")

    def _before(self, now_ms: int, notify: Notify) -> None:
        self._check_released()
        if self.rx is None or self._primed:
            return
        self._primed = True
        notify(self.rx, _BODY)
        notify(self.rx, _ANGLE[:-1] + b"\xe3")  # Bad checksum must leave observations intact.
        notify(self.rx, _ANGLE[:6])
        self._fragment_ms = now_ms

    def _move(self, key: int, now_ms: int, notify: Notify) -> None:
        steps = (now_ms - self._sample_ms) // 500
        if not steps:
            return
        self._sample_ms += steps * 500
        axis, sign = _DIRECTIONS[key]
        angle = self._angles[axis] = min(255, max(0, self._angles[axis] + sign * steps))
        if self.rx is not None:
            if self._fragment_ms is not None and now_ms - self._fragment_ms > 500:
                notify(self.rx, _ANGLE[6:])  # Arrives after the partial frame expired.
                self._fragment_ms = None
            frame = _ANGLE[:6] + bytes((axis, 0xFF, angle))
            notify(self.rx, frame + bytes([sum(frame) & 255]))

    def _write(self, data: bytes) -> None:
        if not self._queried:
            if data != self.query:
                raise ValueError(f"wrong Lunio Smart+ startup query: {data.hex()}")
            self._queried = True
            return
        if not data or sum(data[:-1]) & 0xFF != data[-1]:
            raise ValueError(f"invalid Lunio Smart+ checksum: {data.hex()}")
        if self.clock is None or data.startswith(b"\x6e\x20"):
            if len(data) != 13 or data[:6] != b"\x6e\x20\x0d\x08\x03\x01":
                raise ValueError(f"invalid Lunio Smart+ clock: {data.hex()}")
            year, month, day, hour, minute, second = data[6:12]
            self.clock = datetime(year + 1970, month, day, hour, minute, second)
            return
        if len(data) != 5 or data[:3] != b"\x6e\x01\x00":
            raise ValueError(f"invalid Lunio Smart+ key frame: {data.hex()}")
        key = data[3]
        if key == _RELEASE:
            self.active_key = None
        elif key == self.active_key and key in _DIRECTIONS:
            return
        elif key in _DIRECTIONS or key in _PRESETS:
            self._check_released()
            self.active_key = key
        else:
            raise ValueError(f"unknown Lunio Smart+ key: {key:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    # This fixed app profile takes no product setting. The first writer,
    # first notify and last query service are independent (E-A004).
    properties = route.layout.get("properties", {})
    default = properties.get("*", ())
    tx = rx = None
    query = b""
    for service, chars in route.layout.get("services", {}).items():
        service = service.lower()
        if (writer := _WRITERS.get(service)) is None:
            continue
        query = b"\x00" if service == _NORDIC else bytes.fromhex("6e02010071")
        for char in chars:
            props = properties.get(char, default)
            char = char.lower()
            if tx is None and char == writer and "write" in props:
                tx = char
            if rx is None and "notify" in props:
                rx = char
    if tx is None:
        return None
    return Recipe(LunioSmart(tx, rx, query), observe_after_notify=("observations",))
