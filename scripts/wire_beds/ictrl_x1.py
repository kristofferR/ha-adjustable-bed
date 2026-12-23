"""iCtrl X1 1.91 (8), iCtrlK1 1.91 (1) and iCtrl B1 1.0 (1). Synthetic opaque positions, entry replies and completion.

The app assigns no physical units or direction to the six saved bytes. For
replay a held key changes one byte per refresh. A query returns the new slice.
"""

from scripts.wire_calls import cover, method

from . import Notify, Recipe, Route

BED_TYPES = ("ictrl_x1", "ictrl_k1", "ictrl_b1")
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


class ICtrl:
    def __init__(self, entry: bytes, *, b1: bool, held_home: bool) -> None:
        self.b1 = b1
        self.held_home = held_home
        self.entry = entry
        self.position = bytearray(entry[3:9] or bytes.fromhex("123456789abc"))
        self.queried = self.subscribed = False
        self.held: bytes | None = None
        self.stops = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held or self.stops:
                raise ValueError("incomplete iCtrl release")
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action != "write" or uuid != _WRITE:
            raise ValueError("unexpected iCtrl GATT operation")
        elif not self.subscribed:
            raise ValueError("a reply without a listener is lost")
        elif not self.queried:
            if data != _QUERY:
                raise ValueError("missing iCtrl entry query")
            self.queried = True
            notify(_NOTIFY, self.entry)
            if self.entry == bytes.fromhex("000e00ffffffffff00"):
                notify(_NOTIFY, b"\x00\x01")  # Same entry callback, still layout 30.
        elif data == _STOP:
            self.held = None
            self.stops = (self.stops + 1) % 5
        elif self.stops or (self.held and self.held != data):
            raise ValueError("interrupted iCtrl gesture")
        elif data == _QUERY:
            notify(_NOTIFY, b"\x00\x0e\x00" + self.position)
        elif data in _KEYS:
            offset, step = _KEYS[data]
            if offset and (self.b1 or self.entry[3 + offset:5 + offset] == b"\xff\x00"):
                raise ValueError("iCtrl motor not present")
            self.held = data
            self.position[offset] = (self.position[offset] + step) & 255
        elif (
            len(data) == 12 and data.startswith(bytes.fromhex("ff0a81aafa"))
            and sum(data[2:11]) & 255 == data[11]
        ):
            if self.held_home:
                if self.held:
                    raise ValueError("K1 Home repeated before release")
                self.held = data
            self.position[:] = data[5:11]
            notify(_NOTIFY, bytes.fromhex("ff0501aafaee93"))
        else:
            raise ValueError("unexpected iCtrl command")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    if route.bed_type not in BED_TYPES or _WRITE not in chars or _NOTIFY not in chars:
        return None
    entry = bytes.fromhex(route.receiver_options["entry"])
    b1 = route.bed_type == "ictrl_b1"
    k1 = route.bed_type == "ictrl_k1"
    special = entry[3:9].hex() in {"ffffff00ff00", "ffffff00ffff", "ffffffffff00", "ffffffffffff"}
    held_home = k1 and special
    extra = {}
    if held_home:
        extra["after_hold:move"] = cover("main", "open")
    if not b1:
        extra["after_hold:position"] = method("refresh")
    if b1 or not special:
        extra["after_hold:save"] = method("program_memory_confirmed", 1)
        extra["after_hold:recall"] = method("preset_memory", 1)
    return Recipe(
        ICtrl(entry, b1=b1, held_home=held_home),
        connect=("async_on_connect",),
        lease_control="home" if held_home else "open" if b1 else "main_up" if k1 else "back_up",
        renew=(1200, 800),
        stop_ms=1375,
        extra=extra,
        observe_after_notify=("layout",),
    )
