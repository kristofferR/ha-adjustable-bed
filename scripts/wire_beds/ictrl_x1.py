"""iCtrl X1 1.91 (8). Synthetic opaque positions, entry replies and completion.

The app assigns no physical units or direction to the six saved bytes. For
replay a held key changes one byte per refresh. A query returns the new slice.
"""

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_BASE = "-0000-1000-8000-00805f9b34fb"
_SERVICE, _WRITE, _NOTIFY = ("0000" + short + _BASE for short in ("fff0", "fff3", "fff6"))
_QUERY = bytes.fromhex("ff0381cc4d")
_STOP = bytes.fromhex("ff0581aaf50020")
_KEYS = {
    bytes.fromhex("ff0581aaf50121"): (0, 1),
    bytes.fromhex("ff0581aaf50222"): (0, -1),
    bytes.fromhex("ff0581aaf51030"): (4, 1),
    bytes.fromhex("ff0581aaf52040"): (4, -1),
    bytes.fromhex("ff0581aaf50424"): (2, 1),
    bytes.fromhex("ff0581aaf50828"): (2, -1),
}


class X1:
    def __init__(self, entry: bytes) -> None:
        self.entry = entry
        self.position = bytearray(entry[3:9] or bytes.fromhex("123456789abc"))
        self.queried = self.subscribed = False
        self.held: bytes | None = None
        self.stops = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held or self.stops:
                raise ValueError("incomplete X1 release")
        elif action == "subscribe" and uuid == _NOTIFY and self.queried and not self.subscribed:
            self.subscribed = True
            notify(_NOTIFY, self.entry)
            if self.entry == bytes.fromhex("000e00ffffffffff00"):
                notify(_NOTIFY, b"\x00\x01")  # Same entry callback, still layout 30.
        elif action != "write" or uuid != _WRITE:
            raise ValueError("unexpected X1 GATT operation")
        elif not self.queried and data == _QUERY:
            self.queried = True
        elif not self.subscribed:
            raise ValueError("missing X1 entry query or subscription")
        elif data == _STOP:
            self.held = None
            self.stops = (self.stops + 1) % 5
        elif self.stops or (self.held and self.held != data):
            raise ValueError("interrupted X1 gesture")
        elif data == _QUERY:
            notify(_NOTIFY, b"\x00\x0e\x00" + self.position)
        elif data in _KEYS:
            offset, step = _KEYS[data]
            if self.entry[3 + offset:5 + offset] == b"\xff\x00":
                raise ValueError("X1 motor not present")
            self.held = data
            self.position[offset] = (self.position[offset] + step) & 255
        elif (
            len(data) == 12 and data.startswith(bytes.fromhex("ff0a81aafa"))
            and sum(data[2:11]) & 255 == data[11]
        ):
            self.position[:] = data[5:11]
            notify(_NOTIFY, bytes.fromhex("ff0501aafaee93"))
        else:
            raise ValueError("unexpected X1 command")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    if route.bed_type != "ictrl_x1" or _WRITE not in chars or _NOTIFY not in chars:
        return None
    entry = bytes.fromhex(route.receiver_options["entry"])
    extra = {"after_hold:position": method("refresh")}
    if entry[3:5] != b"\xff\xff":
        extra["after_hold:save"] = method("program_memory_confirmed", 1)
        extra["after_hold:recall"] = method("preset_memory", 1)
    return Recipe(
        X1(entry),
        connect=("async_on_connect",),
        lease_control="back_up",
        renew=(1200, 800),
        stop_ms=1375,
        extra=extra,
        observe_after_notify=("layout",),
    )
