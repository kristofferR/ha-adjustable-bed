"""DoctorSleep 1.3.5 (9). Synthetic UART, travel, reply timing and stored alarms."""

from __future__ import annotations

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_START = "6e9a000008 6e02010071 6e08010178 6e0a000179 6e1a000088 5e1a000179 5e1b00017a 6e2100008f 6e22000090 "
_KEYS = {
    "3i": "24 25 26 27 2b 2c 2d 2e 2f 30 31 45 62 66 b2 b3 f4 f5",
    "o2rm": "24 25 26 27 29 2a 2b 2c 2e 2f 31 3c 45 48 4c 4e 58 59 5f 61 63 64 65 66",
    "garm": "24 25 26 27 2b 2e 31 3c 3f 40 41 42 48 4c 4e 5e 5f 61 63 71 72 75 84 d4 d5 d6 d8",
    "7irm": "24 25 26 27 2b 2c 2d 2e 2f 30 31 3c 3f 40 41 42 45 46 48 4c 4e 58 5e 5f 61 62 63 64 66 b2 b3 f4 f5",
    "kjrm": "24 25 26 27 2b 2c 2e 2f 31 3c 45 46 58 64 66 69",
}
_LIST = "6e2008050100009c"


def _sum(body: bytes) -> bytes:
    return body + bytes([sum(body) & 255])


class DoctorSleep:
    def __init__(self, model: str) -> None:
        self.model = model
        self.keys = bytes.fromhex(_KEYS[model])
        self.init = (
            _START
            + (
                "6e9a100018 6e9a300139 6e9a30023a 6e9a30033b 6e9a30043c 6e9aa000a8 6e9ab000b8"
                if model == "7irm"
                else "6e9ac000c8"
            )
        ).split()
        self.angles = {0x30: 12, 0x34: 4, 0x3C: 7}
        self.row = bytes.fromhex("0201060f4500")
        self.first_list = True
        self.stage = -1
        self.key: int | None = None
        self.due: int | None = None
        self.last = 0

    def _init(self, frame: str, notify: Notify) -> None:
        if self.init[self.stage] != frame:
            raise ValueError(f"expected {self.init[self.stage]} at startup, got {frame}")
        self.stage += 1
        if self.model == "7irm":
            if frame == "6e9a000008":
                notify(_RX, bytes.fromhex("6e900001ff"))
            elif frame == "6e08010178":
                notify(_RX, bytes.fromhex("6e09010179"))
            elif frame.startswith("6e9a30"):
                axis = 0x30 + (int(frame[6:8]) - 1) * 4
                if axis in self.angles:
                    self._angle(axis, notify)
            elif frame == "6e9aa000a8":
                notify(_RX, _sum(bytes.fromhex("6e90a011")))
        elif self.model in ("3i", "garm") and frame == "6e08010178":
            notify(_RX, bytes.fromhex("6e09010078"))
        elif self.model == "garm":
            if frame == "6e0a000179":
                notify(_RX, bytes.fromhex("6e0e00037f"))
            elif frame == "5e1b00017a":
                notify(_RX, _sum(bytes.fromhex("5e1b0001") + bytes(26)))
            elif frame == "6e9ac000c8":
                notify(_RX, bytes.fromhex("6e90c101c0"))

    def _angle(self, axis: int, notify: Notify) -> None:
        notify(_RX, _sum(bytes((0x6E, 0x90, axis, self.angles[axis]))))

    def _press(self, mode: int, key: int, now: int, notify: Notify) -> None:
        if mode or key != 0x6E and key not in self.keys:
            raise ValueError(f"unknown {self.model} key {key:02x} or mode")
        if self.key is not None:
            elapsed = now - self.last
            if key == 0x6E:
                if elapsed < 120:
                    raise ValueError("early END")
            elif key != self.key or elapsed not in (100, 120):
                raise ValueError("press changed before END")
            if self.model == "7irm":
                for axis, up, limit in ((0x30, 0x24, 70), (0x34, 0x26, 45), (0x3C, 0x41, 25)):
                    if self.key in (up, up + 1):
                        delta = elapsed // 100
                        self.angles[axis] = max(
                            0, min(limit, self.angles[axis] + (delta if self.key == up else -delta))
                        )
                        if key == 0x6E:
                            self._angle(axis, notify)
        self.last = now
        self.key = None if key in (0x6E, 0x84) else key

    def _calendar(self, data: bytes, notify: Notify) -> None:
        if data.hex() == _LIST:
            if self.first_list:
                self.first_list = False
            elif self.row:
                notify(_RX, _sum(bytes.fromhex("6e200d050102") + self.row))
        elif data[2:6] == bytes.fromhex("0c080201") and len(data) in (12, 15):
            self.due = 0x20
        elif data[2:6] == bytes.fromhex("0d080301") and self.due == 0x20:
            self.due = None
        elif data[2:6] == bytes.fromhex("0d050101") and data[6:8] == self.row[:2]:
            self.row = data[6:-1]
        elif data[2:6] == bytes.fromhex("08050201") and data[6:7] == self.row[:1]:
            self.row = b""
        else:
            raise ValueError("unknown weekly record")

    def _control(self, data: bytes, now: int, notify: Notify) -> None:
        header, kind, a, b = data[:4]
        if self.due is not None and kind != self.due or self.key and kind != 1:
            raise ValueError("unfinished exchange")
        if header == 0x5E and kind == 3 and self.model == "garm":
            notify(_RX, data)
        elif header != 0x6E:
            raise ValueError(f"unexpected header {data.hex()}")
        elif kind == 1:
            self._press(a, b, now, notify)
        elif kind == 0x20 and self.model == "kjrm":
            self._calendar(data, notify)
        elif kind == 5 and b == {"7irm": 2, "garm": 0, "3i": 0}.get(self.model):
            self.due = 6
        elif (
            kind == 6
            and self.due == 6
            and (a, b) in ((0, 0), (1, 0x2F if self.model == "7irm" else 0x2E))
        ):
            self.due = None
            notify(_RX, _sum(bytes((0x6E, 7, 2 if self.model == "7irm" else 1, 1 if b else 2))))
        elif self.model == "7irm" and kind == 0x13 and a < 24 and b < 60:
            self.due = 0x14
        elif kind == 0x14 and self.due == 0x14 and a < 60 and b == 0xFF:
            self.due = None
        elif kind == 0x88 and self.model == "7irm" and a in (*self.angles, 0x14, 0x18, 0x1C, 0xA0):
            if a in self.angles:
                self.angles[a] = b
            notify(_RX, _sum(bytes((0x6E, 0x90, a, b))))
        elif self.model == "garm" and kind == 0x13 and not a and b in (0, 0x46):
            notify(_RX, bytes.fromhex("6e07010177" if b else "6e07010278"))
        elif self.model == "garm" and kind == 0x88 and a == 0xC2 and b in (16, 32):
            notify(_RX, _sum(bytes((0x6E, 0x90, a, b))))
        elif self.model == "garm" and kind == 0x0B and (a, b) in ((255, 255), (3, 132)):
            pass
        else:
            raise ValueError(f"unexpected {self.model} write {data.hex()}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.stage = -1
            self.due = self.key = None
        elif action == "subscribe" and uuid == _RX and self.stage == -1:
            self.stage = 0
        elif action == "before":
            if self.stage != len(self.init) or self.key is not None or self.due is not None:
                raise ValueError("incomplete exchange")
        elif (
            action == "write"
            and uuid == _TX
            and self.model == "garm"
            and len(data) == 10
            and data.startswith(b"\x6e\x0c\xff")
            and data[5:7] == b"\x6e\x0d"
        ):
            if _sum(data[:4]) != data[:5] or _sum(data[5:9]) != data[5:]:
                raise ValueError("bad RGB checksums")
        elif action != "write" or uuid != _TX or self.stage < 0 or _sum(data[:-1]) != data:
            raise ValueError(f"unexpected endpoint or checksum {data.hex()}")
        elif self.stage < len(self.init):
            self._init(data.hex(), notify)
        else:
            self._control(data, now_ms, notify)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "sync_clock"
            and not declared
            and self.model in ("garm", "3i", "o2rm")
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed has no clock to set."
        ):
            if self.model == "o2rm":
                return "This layout has no alarm or clock"
            return "The legacy countdown has no clock synchronization"
        return None


def build(route: Route) -> Recipe | None:
    model = (route.variant or "").removeprefix("model_")
    if (
        not route.variant
        or not route.variant.startswith("model_")
        or model not in _KEYS
        or route.layout.get("services") != {"6e400001-b5a3-f393-e0a9-e50e24dcca9e": [_TX, _RX]}
        or route.layout.get("properties") != {_TX: ["write"], _RX: ["notify"]}
        or route.receiver_options != ({"version": 1} if model == "7irm" else {})
    ):
        return None
    bed = DoctorSleep(model)
    if model == "o2rm":
        return Recipe(bed, renew=(1200, 800), lease_control="mh_24")
    extra = {}
    for enabled in (True, False):
        request = {
            "alarm": {
                "enabled": enabled,
                "hour": 7 if enabled else 0,
                "minute": 30 if enabled else 0,
                "slot": 1 if model in ("garm", "3i") else 2,
                "slot_provided": model not in ("garm", "3i"),
                "wake_action": "memory_1" if enabled and model != "7irm" else "none",
                "weekdays": [0, 6] if enabled and model == "kjrm" else [],
                "reference_time": "local_start",
                "record_identity": None,
            }
        }
        write = method("configure_alarm", request)
        extra["alarm:enable" if enabled else "alarm:disable"] = (
            steps(method("check_alarm", request), {**write, "bind": "alarm_record_identity"})
            if model == "kjrm"
            else write
        )
    if model == "kjrm":
        extra["alarm:delete"] = method("delete_alarm", 2)
    if model == "7irm":
        extra["angle:back"] = method("set_angle", 0, 30)
    return Recipe(bed, extra=extra, renew=(1200, 800), lease_control="mh_24")
