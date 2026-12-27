"""Emmas Remote 1.0.1 (1) for iPhone, com.sfd.emmas: head, foot and Flat.

The app looks for FFE9 only in FFE5, FFE4 only in FFE0 and FF91 only in FF90. Held
keys end with two zero keys. Flat is sent twice and never followed by a zero key.
Both reply channels carry the massage timer, which this app can only show, so
when the bed reports it here is synthetic, as are properties and link loss.
"""

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

_BT = "-0000-1000-8000-00805f9b34fb"
NAME_STATUS = "0000ff91" + _BT
ROLES = {
    FFE_WRITE: "0000ffe5" + _BT,
    FFE_STATUS: "0000ffe0" + _BT,
    NAME_STATUS: "0000ff90" + _BT,
}
_HELD = {1, 2, 4, 8}
_FLAT = 0x8000000
_MIN_GAP_MS = 100


def report(length: int, status: int, *, flag: int = 0, busy: int = 0) -> bytes:
    data = bytearray(length)
    at = 14 if length == 16 else 15
    data[7], data[at - 1], data[at] = busy, flag, status
    return bytes(data)


# Reports the app ignores: a set flag bit, a busy byte, no known step, another length.
_IGNORED = (report(16, 2, flag=0x20), report(19, 2, busy=1), report(16, 0), report(20, 2))


class EmmasRemote:
    def __init__(self) -> None:
        self.active = 0
        self.zeros_due = 0
        self.flats = 0
        self._last_ms = 0

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if ROLES.get(uuid) != service:
            raise ValueError("Emmas Remote uses one service for each characteristic")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.active = self.zeros_due = self.flats = 0
        elif action == "subscribe" and uuid == FFE_STATUS:
            notify(uuid, report(16, 1))
        elif action == "subscribe" and uuid == NAME_STATUS:
            notify(uuid, report(19, 2))
        elif action == "before":
            if self.active or self.zeros_due:
                raise ValueError("Emmas Remote hold ended without both zero releases")
            self.flats = 0
        elif action == "write" and uuid == FFE_WRITE:
            self._write(data, now_ms, notify)
        else:
            raise ValueError("Unexpected Emmas Remote GATT operation")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if not checked(data):
            raise ValueError("Invalid Emmas Remote checksum")
        if len(data) == 18 and data[:2] == b"\xef\x02" and data[2]:
            notify(NAME_STATUS, report(19, 255))
            return
        key = key_word("e5le", data)
        repeated = (self.active and key == self.active) or self.zeros_due or self.flats == 1
        if repeated and now_ms - self._last_ms < _MIN_GAP_MS:
            raise ValueError("Emmas Remote repeats a key no sooner than after 100 ms")
        self._last_ms = now_ms
        if self.active and key not in (0, self.active):
            raise ValueError("Expected the Emmas Remote release before another key")
        if key == 0:
            if self.flats:
                raise ValueError("Emmas Remote sends no zero key after Flat")
            self.zeros_due = 1 if self.active else 0 if self.zeros_due else 1
            self.active = 0
        elif key in _HELD:
            self.active, self.zeros_due, self.flats = key, 0, 0
        elif key == _FLAT:
            self.flats += 1
            if self.flats > 2:
                raise ValueError("Emmas Remote sends Flat twice")
            if self.flats == 2:
                for ignored in _IGNORED:
                    notify(FFE_STATUS, ignored)
                notify(FFE_STATUS, report(16, 3))
        else:
            raise ValueError("Unknown Emmas Remote frame")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ValueError":
            if name == "sync_clock" and detail == "This bed has no clock":
                return "The app has no clock command."
            if (
                name == "stop_wake_routine"
                and detail == "This bed's alarm cannot be dismissed from Home Assistant"
            ):
                return "The app has no bed alarm to dismiss."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    if (
        route.bed_type != "emmas_remote"
        or route.variant not in (None, "auto")
        or route.entry_data.get("product_type", "standard") != "standard"
        or FFE_WRITE not in services.get(ROLES[FFE_WRITE], ())
    ):
        return None
    return Recipe(
        EmmasRemote(),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "stop:after_recall": steps(method("preset_flat"), method("stop_all")),
            "fault:link_loss": method("hold_control", "head_down", 1000),
            "after_reconnect:flat": method("preset_flat"),
            "rename:limit": method("rename_device", "ABCDEFGHIJKLMNO"),
        },
    )
