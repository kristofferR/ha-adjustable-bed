"""BANVILLE SMART CONTROL 0.0.1 (12), P1/P2 Nordic UART receivers.

Frozen candidate E04–E12, E19–E22, recheck and December 5 addendum Q2–Q5.
Reply values and timing are synthetic. Movement has no position report.
The simulator stores an alarm record without interpreting its calendar mask.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, NamedTuple

from . import Notify, Recipe, Route

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_P2_STATE = bytes.fromhex("2a000007810906000800000b000000")
_P1_STATUS = bytes.fromhex("a50b0000112200000000000000000e0f030000")
_P2_MASSAGE = bytes.fromhex("2a00000281ff0349580223b004")
_LIGHT_QUERY = bytes.fromhex("2a0000048100")
_MFP_PREFIX = bytes.fromhex("2a0000058109")
_MFP_TAIL = bytes.fromhex("ffff00002225124b")
_P1_PRESETS = {0x08000000, 0x1000, 0x4000, 0x8000, 0x10000, 0x40000}
_P1_MASSAGE = {0x200: 0, 0x10000000: 1, 0x800: 2, 0x400: 3}
_MOTION = {
    "2": {1, 2, 4, 8},
    "3": {1, 2, 4, 8, 16, 32},
    "4": {1, 2, 4, 8, 16, 32, 64, 128},
    "5": {1, 2, 4, 8, 5, 10, 16, 32, 64, 128, 80, 160},
}


class Alarm(NamedTuple):
    week: int = 0
    wake: int = 0
    hour: int = 0
    minute: int = 0
    enabled: int = 0
    soft: int = 0


class Banville:
    def __init__(self, driver: str, product: str) -> None:
        self.p2 = driver == "p2"
        self.motion = _MOTION["4" if product == "unknown" else product].copy()
        if product == "5":
            self.motion |= {0x100, 0x200} if self.p2 else {0x40000000, 0x80000000}
        self.active_motion = 0
        self.last_preset: int | None = None
        self.saved_presets: set[int] = set()
        self.has_light = product in {"3", "4", "unknown"}
        self.has_massage = product in {"3", "4"}
        self.wakes = {5, 6, 8} if self.has_light else {5, 6}
        self.clock: tuple[datetime, int] | None = None
        self.alarm = Alarm()
        self.light_on = True
        self.light_parameters = bytes((4, 3, 2, 1))
        self.p1_massage = [2, 3, 4, 1]  # Timer bucket, pattern, raw head and foot.
        self.mfp_queries = 0
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == RX:
            self.subscribed = True
        elif action == "disconnect":
            self.subscribed = False
            self.mfp_queries = 0
        elif action == "before":
            pass
        elif action == "write" and uuid == TX and self.subscribed:
            if not self._write(data, notify):
                raise ValueError(f"unexpected BANVILLE frame: {data.hex()}")
        else:
            raise ValueError(f"unexpected BANVILLE operation {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> bool:
        if self.p2:
            motion_header, motion_length = bytes.fromhex("aa0000010104"), 10
            clock_header, alarm_header = bytes.fromhex("aa0000030108"), bytes.fromhex("aa000003020801")
            alarm_query = bytes.fromhex("2a000003810101")
        else:
            motion_header, motion_length = b"\x05\x02", 7
            clock_header, alarm_header = b"\x07\x04", b"\x07\x05"
            alarm_query = b"\x00\xc0"

        if data.startswith(motion_header) and len(data) == motion_length and data[-1] == 0:
            key = int.from_bytes(data[len(motion_header):-1], "little" if self.p2 else "big")
            return self._key(key)
        if data.startswith(clock_header) and len(data) == len(clock_header) + (8 if self.p2 else 7):
            self._set_clock(data[len(clock_header):])
        elif data.startswith(alarm_header) and len(data) == len(alarm_header) + (7 if self.p2 else 8):
            self._set_alarm(data[len(alarm_header):])
        elif data == alarm_query:
            a = self.alarm
            if self.p2:
                # Recognition compares bytes 0–4 and 6. Byte 5 is unchecked.
                answer = bytes.fromhex("2a000003810001") + bytes((a.week, a.wake, a.hour, a.minute, a.enabled, a.soft))
            else:
                answer = bytes.fromhex("a50c0000") + bytes((a.week, a.hour, a.minute, a.wake, 0, a.enabled, a.soft))
            notify(RX, answer)
        elif not self.p2 and data == b"\x00\xb0":
            timer, pattern, head, foot = self.p1_massage
            fields = ((timer - 1) * 600 if timer > 1 else timer).to_bytes(2, "little")
            answer = _P1_STATUS[:4] + fields + bytes((pattern, head, foot)) + _P1_STATUS[9:]
            notify(RX, answer if self.has_massage else _P1_STATUS)
        else:
            return self.p2 and self._p2_write(data, notify)
        return True

    def _key(self, key: int) -> bool:
        if key == 0 or key in self.motion or not self.p2 and key in _P1_PRESETS:
            self.active_motion = key
            if not self.p2 and key in _P1_PRESETS:
                self.last_preset = key
        elif not self.p2 and self.has_light and key == 0x20000:
            self.light_on = not self.light_on  # P1 defines no light readback.
        elif not self.p2 and self.has_massage and key in _P1_MASSAGE:
            # Only the cycle keys and status encoding are proved. These
            # synthetic buckets change so a stale report cannot pass unnoticed.
            i = _P1_MASSAGE[key]
            self.p1_massage[i] = (self.p1_massage[i] + 1) % (4, 5, 10, 10)[i]
        else:
            return False
        return True

    def _set_clock(self, fields: bytes) -> None:
        year, month, day, weekday, hour, minute, second, *offset = fields
        if self.p2:
            clock = datetime(year + 2000, month, day, hour, minute, second)
            hours = int.from_bytes(bytes(offset), signed=True)
        else:
            clock = datetime(year + 1900, month + 1, day, hour, minute, second)
            weekday += 1
            hours = 0
        if clock.isoweekday() != weekday:
            raise ValueError("BANVILLE clock weekday disagrees with its date")
        self.clock = clock, hours

    def _set_alarm(self, fields: bytes) -> None:
        if not any(fields):
            self.alarm = Alarm()
            return
        if self.p2:
            week, wake, marker, hour, minute, reserved, soft = fields
            valid = (marker, reserved) == (1, 0)
        else:
            week, wake, hour, minute, reserved, marker, enabled, soft = fields
            valid = (reserved, marker, enabled) == (0, 1, 1)
        if not (valid and week == 0xFF and wake in self.wakes and hour < 24 and minute < 60 and soft in (0, 1)):
            raise ValueError(f"invalid BANVILLE alarm fields: {fields.hex()}")
        self.alarm = Alarm(week, wake, hour, minute, 1, soft)

    def _p2_write(self, data: bytes, notify: Notify) -> bool:
        if data == _MFP_PREFIX + b"\x01" + _MFP_TAIL and self.mfp_queries < 2:
            # First report requests the same index (0 & 1 != 1). The retry
            # reports index 1 and sets the cached RGB mode.
            self.mfp_queries += 1
            match = int(self.mfp_queries == 2)
            notify(RX, bytes.fromhex("2a000005810e") + bytes((match, 1, 0, 0, 0, 0, 2)))
        elif data == bytes.fromhex("2a0000078100"):
            notify(RX, _P2_STATE)
        elif self.has_light and data == _LIGHT_QUERY:
            # A mode other than 0/2 leaves the MFP-derived mode in place.
            notify(RX, bytes.fromhex("2a0000048106ff") + bytes((self.light_on,)) + self.light_parameters)
        elif self.has_light and data == (
            bytes.fromhex("aa000004010602") + bytes((not self.light_on,)) + self.light_parameters
        ):
            self.light_on = not self.light_on
        elif self.has_massage and data == bytes.fromhex("2a000002810103"):
            notify(RX, _P2_MASSAGE)
        elif self.has_massage and data.startswith(bytes.fromhex("aa0000020101")) and len(data) == 7:
            # The report decodes to timer 2, pattern 4, head 4, foot 2.
            # The APK proves the shared index bytes, with no disambiguating
            # action field or hardware effect. Preserve the synthetic report.
            return data[6] in {3, 1, 0}
        elif len(data) == 7 and data.startswith(bytes.fromhex("aa000001")) and data[5] == 1:
            op, key = data[4], data[6]
            if op == 3 and key in {9, 1, 3, 4, 5, 6}:
                self.last_preset = key
            elif op == 5 and key in {0x21, 0x23, 0x24, 0x25, 0x26}:
                self.saved_presets.add(key - 0x20)
            else:
                return False
        else:
            return False
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


def _configure_alarm(wake: str, hour: int, minute: int, *, gentle: bool = False) -> dict[str, Any]:
    return {
        "method": "configure_alarm", "kwargs": {}, "args": [{"alarm": {
            "enabled": wake != "none", "hour": hour, "minute": minute, "weekdays": [],
            "wake_action": wake, "gentle_wake": gentle, "confirm_custom_position": True,
            "reference_time": "local_start", "record_identity": None,
        }}],
    }


def build(route: Route) -> Recipe | None:
    driver, _, product = (route.variant or "").partition("_")
    if driver not in {"p1", "p2"} or product not in {*_MOTION, "unknown"}:
        return None
    chars = route.layout.get("services", {}).get(SERVICE, ())
    props = route.layout.get("properties", {})
    if not (
        TX in chars and RX in chars
        and "write-without-response" in props.get(TX, ())
        and {"notify", "indicate"}.intersection(props.get(RX, ()))
    ):
        return None
    bed = Banville(driver, product)
    extra = {"alarm:enable": (
        _configure_alarm("memory_2", 22, 17, gentle=True) if bed.p2
        else _configure_alarm("memory_1", 6, 42)
    )}
    if 8 in bed.wakes:
        extra["alarm:massage"] = _configure_alarm("massage", 5, 35)
    extra["alarm:disable"] = _configure_alarm("none", 0, 0)
    return Recipe(
        bed, extra=extra, timed_lease=True,
        # Exercise extension at 900 ms, including a final P2 refresh due exactly at expiry.
        renew=(1100, 900),
        observe_after={
            "button:banville_refresh": ("status", "alarm"),
            **dict.fromkeys(extra, ("alarm",)),
        },
    )
