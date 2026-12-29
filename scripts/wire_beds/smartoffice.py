"""Independent receiver for SmartOffice desks, TV mounts and shared startup."""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_beds import Notify, Recipe, Route, gatt_properties
from scripts.wire_calls import method

_DOT = (
    "00001000-0000-1000-8000-00805f9b34fb",
    "00001001-0000-1000-8000-00805f9b34fb",
    "00001002-0000-1000-8000-00805f9b34fb",
)
_UART = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
_SOFTWARE = "00002a28-0000-1000-8000-00805f9b34fb"
_MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"
_STARTUP_REPORTS = {
    "cb24": "a50b0000025905030600000000010000",
    "cb25": "a50d000065172c074d003500000000000000",
    "f23": "a50e0002070000000000000200aa21436587819a5005aa",
    "notify_only": "000000010203184000001234564f05",
}


@dataclass
class SmartOffice:
    model: str
    tx: str
    rx: str
    peer: str
    manufacturer: bytes
    desk_cm: bool = True
    height: int = 100
    tv_mode: int = 0
    mode_presses: int = 0
    calibration_writes: int = 0
    subscribed: bool = False
    last_write: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.rx:
            self.subscribed = True
            if self.model in ("dot_desk", "desk_bt"):
                self._height(notify)
            elif self.model != "shared":
                self._mount(notify)
            elif report := _STARTUP_REPORTS.get(self.peer):
                notify(self.rx, bytes.fromhex(report))
            return b""
        if action in ("before", "disconnect", "unsubscribe"):
            return b""
        if action == "read" and uuid in (_SOFTWARE, _MANUFACTURER):
            return b"150" if uuid == _SOFTWARE else self.manufacturer
        if action != "write" or uuid != self.tx or not self.subscribed:
            raise ValueError(f"Unexpected SmartOffice GATT operation {action} on {uuid}")
        if now_ms and self.last_write is not None and now_ms - self.last_write < 100:
            raise ValueError("SmartOffice writes must leave a sender tick between frames")
        self.last_write = now_ms
        if self.model in ("dot_desk", "desk_bt"):
            self._desk(data, notify)
        elif self.model == "shared":
            self._shared(data, notify)
        else:
            self._tv(data, notify)
        return b""

    def _height(self, notify: Notify) -> None:
        if self.desk_cm:
            high, middle, low = (int(digit) for digit in f"{self.height:03}"[-3:])
        else:
            high, middle, low = (
                int(digit) for digit in f"{round(self.height / 2.54 * 10):03}"[-3:]
            )
            middle |= 0x10
        notify(self.rx, bytes((0xAA, 0x0A, high, middle, low)))

    def _desk(self, data: bytes, notify: Notify) -> None:
        if len(data) != 8 or data[:3] != b"\0\0\xaa" or data[-3:] != b"\0\0\x55":
            raise ValueError("Invalid desk frame")
        match int.from_bytes(data[3:5], "big"):
            case 0x1000 if self.model == "desk_bt":
                self._height(notify)
            case 0x1010:
                self.height += 1
                self._height(notify)
            case 0x1020:
                self.height -= 1
                self._height(notify)
            case 0x1031 | 0x1032 | 0x1033 | 0x1040 | 0x1050:
                self._height(notify)
            case 0x1061 | 0x1062 | 0x1063:
                notify(self.rx, b"\xaa\x7f")
            case 0x1081 | 0x1082:
                self.desk_cm = data[4] == 0x81
                self._height(notify)
            case _:
                raise ValueError(f"No desk operation for {data.hex()}")

    def _mount(
        self, notify: Notify, state: int = 0, horizontal: int = 2, vertical: int = 2
    ) -> None:
        notify(self.rx, bytes((0xAE, 0xA7, 0, 0xFF, state, horizontal, vertical, self.tv_mode, 0)))

    def _tv(self, data: bytes, notify: Notify) -> None:
        if (
            len(data) != 8
            or data[:3] != b"\xae\xa7\x04"
            or data[4:] != bytes((0, data[3] + 4, 0xBC, 0xB7))
        ):
            raise ValueError("Invalid TV mount frame")
        match data[3]:
            case 0x10 | 0x11:
                self._mount(notify, vertical=data[3] - 0x10)
            case 0x12 | 0x13 if self.model != "topsky_73p":
                self._mount(notify, horizontal=0x13 - data[3])
            case 0x14:
                self.mode_presses += 1
                if self.mode_presses == 6:
                    self.tv_mode ^= 1
                    self.mode_presses = 0
                    self._mount(notify)
            case 0x16 | 0x17:
                self._mount(notify)
            case 0x18:
                self.calibration_writes += 1
                self._mount(notify, state=0 if self.calibration_writes == 3 else 1)
            case 0x19:
                self.calibration_writes = 0
                self._mount(notify)
            case 0x40:
                self._mount(notify)
            case _:
                raise ValueError(f"No TV operation for {data.hex()}")

    def _shared(self, data: bytes, notify: Notify) -> None:
        if self.peer == "cb37":
            if data.hex() == "2a000005810901ffff00002225124b":
                notify(self.rx, bytes.fromhex("2a00000581000701050203340200000000000000"))
                return
            if data.hex() == "2a000005810902ffff00002225124b":
                notify(self.rx, bytes.fromhex("2a000005810000020301000800ff000000000000"))
                return
            if data.hex() == "2a000005810904ffff00002225124b":
                notify(self.rx, bytes.fromhex("2a00000581000003000000000000000000000000"))
                return
            if data.hex() == "2a0000058200":
                notify(self.rx, bytes.fromhex("2a00000582002056312e302020202020202020"))
                return
            if len(data) == 14 and data[:6] == b"\xaa\0\0\x03\x01\x08":
                return
        if self.peer in ("cb25", "f23", "elevate") and data.hex() == "5a0b00a5":
            if self.peer == "elevate" or self.manufacturer.lower() == b"star":
                return
        if (
            self.peer == "f23"
            and len(data) == 11
            and data[:3] == b"\x5a\x14\x07"
            and data[-1] == 0xA5
        ):
            return
        if self.peer == "dotbase" and data.hex() == "a55a290100011603":
            notify(self.rx, bytes.fromhex("a55a00011601000012340656312e3820200748572e30312e302000000000"))
            return
        raise ValueError(f"Unexpected shared startup packet {data.hex()} on {self.peer}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if name == "sync_clock" and self.peer not in ("cb37", "f23"):
            return "This model has no SmartOffice clock command."
        if name in ("memory_recall_1", "memory_program_1") and self.model == "shared":
            return "The exact-target startup route has no office preset controls."
        return None


def build(route: Route) -> Recipe | None:
    if route.variant not in ("dot_desk", "desk_bt", "topsky", "topsky_73p", "dot_tv", "shared"):
        return None
    service, tx, rx = _DOT if route.variant == "dot_desk" else _UART
    if set(route.layout.get("services", {}).get(service, ())) != {tx, rx}:
        return None
    if "write-without-response" not in gatt_properties(route.layout, tx):
        return None
    options = route.receiver_options
    peer = options.get("peer", "")
    maker = options.get("manufacturer", "").encode("ascii")
    extras = (
        {"retry:config": {**method("sync_clock"), "before": {"wait_ms": 12000}}}
        if peer == "cb37"
        else {}
    )
    return Recipe(
        SmartOffice(route.variant, tx, rx, peer, maker),
        blocked_hold=route.variant == "shared",
        omit_undeclared_prefixes=("head_", "back_", "legs_", "feet_", "preset_flat"),
        lease_control="height_up"
        if route.variant in ("dot_desk", "desk_bt")
        else "tilt_up"
        if route.variant != "shared"
        else None,
        renew=(1250, 750) if route.variant != "shared" else None,
        stop_ms=1375 if route.variant != "shared" else None,
        extra=extras,
    )
