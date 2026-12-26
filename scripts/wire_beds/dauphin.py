"""DAUPHIN SMART CONTROL 0.0.1 (14), com.okin.dauphin, CONFORT and DUO.

A33 and its transport recheck establish the P2 suffix and double release.
The setupAlarm field order and soft flag use the later repository correction
in dauphin_vectors.jsonl (e0019664c). The two sets of MFP/light inputs, readback,
cycle steps, latency and dropout are synthetic. No position is decoded.
"""

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_PAGE_1 = bytes.fromhex("2a000005810901ffff00002225124b")
_PAGE_2 = bytes.fromhex("2a000005810902ffff00002225124b")
_SETTINGS = bytes.fromhex("2a0000078100")
_MASSAGE = bytes.fromhex("2a000002810103")
_LIGHT = bytes.fromhex("2a0000048100")


class Dauphin:
    loss_deadline_ms = 200

    def __init__(self, p2: bool, duo: bool, soft_wake: bool) -> None:
        self.p2, self.duo = p2, duo
        self.keys = {1, 2, 4, 8, 16, 32}
        if duo:
            # Combined tilts are 50/A0. The fifth motor is the shared foot.
            self.keys |= {5, 10, 64, 128, 80, 160}
            self.keys |= {0x100, 0x200} if p2 else {0x40000000, 0x80000000}
        if not p2:
            self.keys |= {0x08000000, 0x1000, 0x4000, 0x8000, 0x10000, 0x40000}
        self.subscribed = self.ready = self.lost_head = False
        self.held: int | None = None
        self.last_ms = 0
        self.release_at: int | None = None
        self.page = 0
        self.alarm = self._alarm_report(255, 5, 7, 45, soft_wake)
        self.timer, self.mode = 2, 3
        self.head, self.foot = (2, 2) if p2 else (7, 3)
        self.first_status = True
        self.light = bytes.fromhex("02013c5080c4")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _RX and not self.subscribed:
            self.subscribed = True
            self.page = 1 if self.p2 else 0
        elif action == "disconnect":
            self.lost_head = self.held == 1 and 0 < now_ms - self.last_ms < 200
            self.subscribed = self.ready = False
            self.held = self.release_at = None
            # Use the other documented light setting after the outage.
            self.light = bytes.fromhex("0000281020ff")
        elif action == "before":
            if self.held is not None or self.release_at is not None:
                raise ValueError("DAUPHIN movement ended without both STOPs")
        elif action == "write" and uuid == _TX and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected DAUPHIN {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.page:
            self._feature_page(data, notify)
            return
        if self.p2 and self.ready and data == bytes.fromhex("aa0000010200"):
            self.held = self.release_at = None
            return
        header = bytes.fromhex("aa0000010104") if self.p2 else b"\x05\x02"
        if (
            self.ready
            and len(data) == (10 if self.p2 else 7)
            and data.startswith(header)
            and not data[-1]
        ):
            key = int.from_bytes(data[len(header) : -1], "little" if self.p2 else "big")
            self._key(key, now_ms)
            return
        if self.held is not None or self.release_at is not None:
            raise ValueError("DAUPHIN write before release")
        clock = bytes.fromhex("aa0000030108") if self.p2 else b"\x07\x04"
        alarm = bytes.fromhex("aa000003020801") if self.p2 else b"\x07\x05"
        if data.startswith(clock) and len(data) == (14 if self.p2 else 9):
            y, m, d, day, h, minute, s, *_ = data[len(clock) :]
            local = datetime(y + (2000 if self.p2 else 1900), m + (not self.p2), d, h, minute, s)
            if day != local.weekday() + self.p2:
                raise ValueError("DAUPHIN weekday mismatch")
            self.ready = True
        elif not self.ready:
            raise ValueError("expected DAUPHIN clock")
        elif data == (bytes.fromhex("2a000003810101") if self.p2 else b"\x00\xc0"):
            notify(_RX, self.alarm)
        elif data.startswith(alarm) and len(data) == (14 if self.p2 else 10):
            self._set_alarm(data[len(alarm) :])
        elif not self.p2 and data == b"\x00\xb0":
            notify(_RX, self._status())
        elif self.p2:
            self._p2(data, notify)
        else:
            raise ValueError(f"unexpected DAUPHIN frame {data.hex()}")

    def _feature_page(self, data: bytes, notify: Notify) -> None:
        if self.page == 1 and data == _PAGE_1:
            if self.lost_head:
                self.page = 0
                reply = "2a000005810e01010000000001"
            else:
                self.page = 2
                reply = "2a000005810e01000000000001"
        elif self.page == 2 and data == _PAGE_2:
            self.page = 0
            reply = "2a000005810e02020000000000"
        else:
            raise ValueError(f"expected DAUPHIN MFP page {self.page}")
        notify(_RX, bytes.fromhex(reply))

    def _key(self, key: int, now_ms: int) -> None:
        if self.release_at is not None:
            if key or now_ms != self.release_at:
                raise ValueError("DAUPHIN second STOP due after 100 ms")
            self.release_at = None
        elif not self.p2 and key == 3:
            self.held = None
        elif not key:
            self.held = None
            self.release_at = now_ms + 100
        elif self.held is not None and (self.held != key or now_ms - self.last_ms != 200):
            raise ValueError("DAUPHIN hold changed before STOP or missed a refresh")
        elif key in self.keys:
            self.held, self.last_ms = key, now_ms
        elif self.p2 or self.duo:
            raise ValueError("unsupported DAUPHIN motion")
        elif key == 0x200:
            self.timer = (self.timer + 1) % 4
        elif key == 0x10000000:
            self.mode = self.mode % 4 + 1
        elif key == 0x800:
            self.head = (self.head + 1) % 10
        elif key == 0x400:
            self.foot = (self.foot + 1) % 10
        elif key != 0x20000:  # P1 light toggle is blind.
            raise ValueError("unknown DAUPHIN P1 key")

    def _status(self) -> bytes:
        if self.duo:
            return bytes.fromhex("a50b0000000000000000000000008a9b060000")
        # 00 B0 asks for both massage and settings. Exercise both lengths.
        duration = (0, 1, 600, 1200)[self.timer].to_bytes(2, "little")
        frame = (
            bytes.fromhex("a50b0000") + duration + bytes((self.mode, 0x30 | self.head, self.foot))
        )
        if self.first_status:
            self.first_status = False
            return frame
        return frame + bytes.fromhex("00000000008a9b030000")

    def _p2(self, data: bytes, notify: Notify) -> None:
        if data == _SETTINGS:
            notify(_RX, bytes.fromhex("2a0000078109330055000077"))
        elif (
            len(data) == 7
            and data.startswith(bytes.fromhex("aa0000010301"))
            and data[-1] in {9, 1, 3, 4, 5, 6}
        ):
            return  # P2 slot recall and save have no position or slot readback.
        elif (
            len(data) == 7
            and data.startswith(bytes.fromhex("aa0000010501"))
            and data[-1] in {0x21, 0x23, 0x24, 0x25, 0x26}
        ):
            return
        elif self.duo:
            raise ValueError("unsupported DAUPHIN DUO control")
        elif data == _LIGHT:
            notify(_RX, bytes.fromhex("2a0000048106") + self.light)
        elif (
            data.startswith(bytes.fromhex("aa0000040106")) and len(data) == 12 and data[7] in (0, 1)
        ):
            if data[6] != self.light[0] or data[8:] != self.light[2:]:
                raise ValueError("DAUPHIN light lost the reported mode or channels")
            self.light = data[6:]
        elif data == _MASSAGE:
            notify(_RX, self._massage_report())
        elif len(data) == 7 and data.startswith(bytes.fromhex("aa0000020101")):
            self._massage_key(data[-1])
        else:
            raise ValueError(f"unknown DAUPHIN P2 frame {data.hex()}")

    def _massage_key(self, key: int) -> None:
        if key == 0x41:
            self.timer = 0
        elif 0x49 <= key <= 0x4B:
            self.timer = key - 0x48
        elif 0x42 <= key <= 0x45:
            self.mode = key - 0x41
        elif 0x4F <= key < 0x53:
            self.head = key - 0x4F
        elif 0x53 < key <= 0x57:
            self.foot = key - 0x53
        elif key != 0x53:
            raise ValueError("unknown DAUPHIN massage key")
        # 53 encodes both head 4 and foot 0. Keep the previous report for this alias.

    def _massage_report(self) -> bytes:
        if not self.timer:
            return bytes.fromhex("2a000002810103230100350100")
        head = (min(self.mode, 2) << 4) | (0, 1, 3, 6, 9)[self.head]
        foot = (self.mode << 4) | (0, 1, 5, 6, 9)[self.foot]
        return (
            bytes.fromhex("2a000002810103")
            + bytes((head, 0x58, 2, foot))
            + (0, 600, 601, 1201)[self.timer].to_bytes(2, "little")
        )

    def _set_alarm(self, data: bytes) -> None:
        if self.p2:
            days, mode, enabled, hour, minute, reserved, soft = data
            flag = enabled
        else:
            days, mode, hour, minute, reserved, enabled, flag, soft = data
        if any(data) and (
            (days, enabled, flag, reserved) != (255, 1, 1, 0)
            or mode not in ({5, 6} if self.duo else {5, 6, 8})
            or hour >= 24
            or minute >= 60
            or soft not in (0, 1)
        ):
            raise ValueError("invalid DAUPHIN alarm fields")
        self.alarm = self._alarm_report(days, mode, hour, minute, soft)

    def _alarm_report(self, days: int, mode: int, hour: int, minute: int, soft: int) -> bytes:
        if self.p2:
            return bytes.fromhex("2a000003810101") + bytes(
                (days, mode, bool(mode), hour, minute, soft)
            )
        return bytes.fromhex("a50c0000") + bytes((days, mode, hour, minute, 0, bool(mode), soft))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_head
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The original link dropped during a held head-up command."
        if declared or error != "ServiceValidationError":
            return None
        if (
            not self.p2
            and name in {"memory_program_1", "memory_program_2"}
            and detail == "Contract Test Bed does not support memory programming."
        ):
            return "P1 recalls the memory positions but only P2 has a save command."
        if (
            (not self.p2 or self.duo)
            and name in {"lights_on", "lights_off"}
            and detail == "Contract Test Bed does not support light power."
        ):
            return "Discrete light power requires a P2 receiver with lighting."
        if (
            self.duo
            and name == "lights_toggle"
            and detail == "Contract Test Bed does not support light toggle."
        ):
            return "The DUO layout has no lighting."
        return None


def _alarm(wake: str) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": wake != "none",
                "hour": 6 if wake == "massage" else 23,
                "minute": 45 if wake == "massage" else 7,
                "weekdays": list(range(7)),
                "wake_action": wake,
                "confirm_custom_position": True,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("product_type")
    if route.variant not in {"p1", "p2"} or model not in {"confort", "duo"}:
        return None
    services = route.layout.get("services", {})
    chars = services.get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    if (
        _TX not in chars
        or _RX not in chars
        or any(sum(group.count(uuid) for group in services.values()) != 1 for uuid in (_RX, _TX))
        or "write-without-response" not in props.get(_TX, default)
        or not {"notify", "indicate"}.intersection(props.get(_RX, default))
    ):
        return None
    bed = Dauphin(
        route.variant == "p2", model == "duo", route.receiver_options.get("soft_wake", False)
    )
    control = "left_head_up" if bed.duo else "head_up"
    extra = {}
    if bed.p2 and not bed.duo:
        extra["massage:wrap"] = press("dauphin_massage_mode")
        extra["massage:off"] = method("set_massage_timer", 0)
        extra["massage:from_idle"] = press("dauphin_massage_mode")
    extra["alarm:enable"] = _alarm("memory_1" if bed.duo else "massage")
    extra["alarm:disable"] = _alarm("none")
    extra["alarm:restore"] = _alarm("memory_1")
    extra["fault:link_loss"] = method("hold_control", control, 1000)
    extra["after_reconnect:refresh"] = press("dauphin_refresh")
    if bed.p2 and not bed.duo:
        extra["after_reconnect:light"] = method("lights_toggle")
    if not bed.p2:
        extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(bed, lease_control=control, renew=(1200, 800), loss_after_ms=135, extra=extra)
