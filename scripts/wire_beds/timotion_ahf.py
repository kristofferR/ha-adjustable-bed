"""AHF Remote (com.timotion.ahf 1.0.4 build 7), repaired report and audit 002.

E03–E10 and V001–V017 give the two key groups, triple neutral and status
checksum. The app inherits its write type. Properties, lamp changes, report
timing, loss and the locked status on reconnect are synthetic. The status
has no position fields or command acknowledgements.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_STATUS = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_LIGHT = (0, 0x20)
# One disabled bit per control pair, then Night and Chair. Light has no lock.
_LOCK_MASK = {
    (1, 0): 1,
    (2, 0): 1,
    (4, 0): 2,
    (8, 0): 2,
    (16, 0): 4,
    (32, 0): 4,
    (0, 1): 8,
    (0, 2): 8,
    (0, 4): 16,
    (0, 8): 16,
    (0, 16): 32,
    _LIGHT: 0,
    (0, 64): 64,
}
_LOCKED = {"locked:control_1_up": "Control 1 up", "locked:chair": "Chair"}


class Ahf:
    loss_deadline_ms = 207  # Initial 100 ms, one delivered write, then a 100 ms refresh.

    def __init__(self, *, lamp_during_press: bool) -> None:
        self.lamp_during_press = lamp_during_press
        self.subscribed = self.ready = self.lost_held = False
        self.held: tuple[int, int] | None = None
        self.neutrals = 0
        self.status = bytearray.fromhex("9d0000000000000000000000000000")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _STATUS and not self.subscribed:
            self.subscribed = True
        elif action == "read" and uuid == _STATUS and self.subscribed:
            self.ready = True
            return bytes(self.status)
        elif action == "disconnect":
            self.lost_held = self.held == (1, 0) and not self.neutrals
            self.subscribed = self.ready = False
            self.held = None
            self.neutrals = 0
            self.status = bytearray.fromhex("9dff410380ff010203040506070867")
            self.lamp_during_press = True
        elif action == "before":
            if self.held or self.neutrals:
                raise ValueError("AHF command ended without three neutral writes")
        elif action == "write" and uuid == _WRITE and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError("Unexpected AHF GATT operation")
        return b""

    def _lamp_changed(self, notify: Notify) -> None:
        self.status[3] = int(not self.status[3])
        self.status[14] = sum(self.status[2:14]) & 0x7F
        notify(_STATUS, bytes(self.status))

    def _write(self, data: bytes, notify: Notify) -> None:
        if (
            len(data) != 11
            or data[:3] != b"\xdd\xdd\xff"
            or data[3] != data[4]
            or data[5] != data[6]
            or data[7:] != bytes(4)
        ):
            raise ValueError("Invalid AHF key frame")
        key = data[3], data[5]
        if key == (0, 0):
            self.neutrals = (self.neutrals + 1) % 3
            if not self.neutrals:
                self.held = None
            return
        if self.neutrals or (self.held and self.held != key):
            raise ValueError("AHF key changed before release")
        if key not in _LOCK_MASK:
            raise ValueError("Expected a single AHF action from neutral")
        if not self.ready or self.status[2] & _LOCK_MASK[key]:
            raise ValueError("AHF action unavailable in current status")
        if self.held is None and key == _LIGHT and self.lamp_during_press:
            self._lamp_changed(notify)
        self.held = key

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared or not self.lost_held:
            return None
        if (
            name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped between held Control 1 refreshes, before cleanup."
        if (
            self.ready
            and self.status[2] == 0x41
            and name in _LOCKED
            and error == "ValueError"
            and detail == f"{_LOCKED[name]} is locked on the bed. Unlock it, then try again"
        ):
            return "The new session's status locks Control 1 and Chair."
        return None


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    modes = {"write", "write-without-response"}
    required = {"read", "notify"}
    if (
        route.bed_type != "timotion_ahf"
        or route.variant not in (None, "auto")
        or not {_WRITE, _STATUS}.issubset(chars)
        or modes.isdisjoint(props.get(_WRITE, props.get("*", modes)))
        or not required.issubset(props.get(_STATUS, props.get("*", required)))
    ):
        return None
    return Recipe(
        Ahf(lamp_during_press=route.receiver_options.get("lamp_during_press", False)),
        lease_control="control_1_up",
        renew=(1200, 800),
        loss_after_ms=150,
        extra={
            "fault:link_loss": method("hold_control", "control_1_up", 1000),
            "locked:control_1_up": method("hold_control", "control_1_up", 1000),
            "locked:chair": method("hold_control", "chair", 1000),
            "after_reconnect:control_2_up": method("move_legs_up"),
            "after_reconnect:light": method("lights_toggle"),
        },
    )
