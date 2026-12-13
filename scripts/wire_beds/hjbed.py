"""HJBed 2.1.2, accepted report repair 002, BJRN on W1.

The three menu acknowledgements are common-static-notifications.json
literals. The extended light and motor reports use vector_suite.py's RX
shape. Receiver timing, rate of travel and initial values are synthetic.
"""

from __future__ import annotations

from . import Notify, Recipe, Route

_TX = "d44bc439-abfd-45a2-b575-925416129600"
_MENU = {
    "6e08010178": "6e09010078",
    "6e0a000179": "6e0e00037f",
    "6e15010185": "6e16010186",
}
_MOTION = {
    0x24: (1,), 0x25: (-1,), 0x26: (2,), 0x27: (-2,), 0x29: (1, 2), 0x2A: (-1, -2),
    0x3F: (3,), 0x40: (-3,), 0x41: (4,), 0x42: (-4,),
}


def _report(group: int, selector: int, *payload: int) -> bytes:
    data = bytes([0x6E, 0x20, 7 + len(payload), group, selector, 2, *payload])
    return data + bytes([sum(data) & 255])


class HJBed:
    def __init__(self, properties: list[str]) -> None:
        # Selection tests properties.write even if the app would subsequently
        # use writeWithoutResponse on a dual-property characteristic.
        self.refusal = None
        if "write-without-response" in properties and "write" not in properties:
            self.refusal = {
                "error": "ValueError",
                "detail": "HJBed requires its writable and notification characteristics",
            }
        self.rx: str | None = None
        self.unlocked = False
        self.clock_set = False
        self.light = False
        self.last = 0
        self.axes: tuple[int, ...] = ()
        self.travel = dict.fromkeys(range(1, 5), 2000)

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if action == "subscribe" and uuid == "d44bc439-abfd-45a2-b575-925416129601":
            # Discovery uses the first notifying characteristic on a matched service.
            self.rx = uuid
        if action == "disconnect":
            self.rx = None
            self.unlocked = self.clock_set = False
            self.axes = ()
        if action != "write":
            return b""
        if not self.rx or uuid != _TX or data[0] != 0x6E or sum(data[:-1]) % 256 != data[-1]:
            raise ValueError("invalid HJBed W1 write")
        if data.hex() == "6e02010071":
            self.unlocked = True
        elif not self.unlocked:
            raise ValueError("expected ExitLimit after subscription")
        elif data[:6] == bytes.fromhex("6e0c20080201") and len(data) == 12:
            self.clock_set = True
        elif data[:6] == bytes.fromhex("6e0d20080301") and len(data) == 13:
            if not self.clock_set:
                raise ValueError("calendar requires the timestamp first")
            self.clock_set = False
        elif reply := _MENU.get(data.hex()):
            notify(self.rx, bytes.fromhex(reply))
        elif len(data) == 5 and data[1:3] == b"\x01\x00":
            code = data[3]
            for axis in self.axes:
                value = self.travel[abs(axis)] + (now_ms - self.last) * (1 if axis > 0 else -1)
                self.travel[abs(axis)] = min(4500, max(0, value))
                if code == 0x6E or now_ms - self.last >= 100:
                    notify(self.rx, _report(1, 3, abs(axis), 0, self.travel[abs(axis)] // 100))
            self.last = now_ms
            self.axes = _MOTION.get(code, ())
            if code == 0x3C:
                self.light = not self.light
                notify(self.rx, _report(3, 1, 0, int(self.light)))
        else:
            raise ValueError("unrecognized BJRN frame")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal is not None:
            if name == "connect" and {"error": error, "detail": detail} == self.refusal:
                return "HJBed selection requires write, even when write-without-response is present"
            if error == "ConnectionError" and detail == "The HJBed BLE session changed":
                return "No active session after the rejected setup"
        return None


def build(route: Route) -> Recipe | None:
    if route.variant != "hj_bedbjrn":
        return None
    return Recipe(HJBed(route.layout.get("properties", {}).get("*", [])))
