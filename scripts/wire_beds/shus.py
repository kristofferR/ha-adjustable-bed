"""SHUS 1.0.1 (6) guest BLE route, A181 E04–E07 and E09.

The offline vectors establish the packet shapes. Initial state, reporting
cadence and travel speed are synthetic. The model samples movement on GATT
activity, and firmness settles by the next report. Excluded fields are zero
placeholders. The app's status parser does not establish when hardware sends
heat or clock flags, so the model uses the documented settings and body reports.
"""

from __future__ import annotations

from datetime import datetime
from functools import reduce
from operator import xor

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method

_WRITE = "00003001-0606-0505-0404-030302020101"
_NOTIFY = "00003002-0606-0505-0404-030302020101"
_HEARTBEAT = bytes.fromhex("aa07c9000000ce")
_MOTION_UNAVAILABLE = "This movement is unavailable for the selected SHUS lift layout."
_LIFT_PROBES = frozenset({
    "head_up", "head_down", "head_stop", "back_up", "back_down", "back_stop",
    "legs_up", "legs_down", "legs_stop", "feet_up", "feet_down", "feet_stop",
    "stop_all", "preset_flat", "memory_recall_1", "memory_program_1",
})
_ABSENT_CONTROLS = {
    **dict.fromkeys(
        (f"{axis}_{action}" for axis in ("lumbar", "neck", "pillow", "tilt", "hip", "bed_height")
         for action in ("up", "down", "stop")),
        "The app's lift layouts only address the heads and foot.",
    ),
    **dict.fromkeys(("lights_on", "lights_off", "lights_toggle"), "The app has no BLE light command."),
    **dict.fromkeys(("massage_toggle", "massage_off"), "The app has no BLE massage command."),
    "preset_anti_snore": "The app exposes anti-snore as a mode, with no lift target.",
    "preset_zero_g": "The app exposes Flat, Relax and TV lift targets.",
}
_SCHEDULE_ACTIONS = ("set_alarm:True", "set_alarm:False", "inflation:on", "inflation:off")


def _status(subtype: int, fields: bytes) -> bytes:
    return bytes((0xBB, len(fields) + 5, 0x31, subtype)) + fields + b"\x00"


class _Shus:
    def __init__(self, product: str, lift: str) -> None:
        self.product = product
        self.lift = lift
        self.heat = 3
        self.body = bytes((40, 60))
        self.saved_body = self.body
        self.waist = bytes((20, 15))
        self.saved_waist = self.waist
        self.mode = 1
        self.inflation = bytes((7, 45, 0))
        self.awakening = bytes((7, 0, 0))
        # Report order is left head, right head, left foot, right foot.
        self.position = [300, 700 if lift == "split" else 300, 1000, 1000]
        self.target = self.position.copy()
        self.sample_ms = 0
        self.report_ms = 0
        self.last_settings = b""

    def _advance(self, now_ms: int) -> None:
        # One wire position increment per 100 ms; keep fractional travel when
        # another operation samples us between two whole increments.
        elapsed = now_ms - self.sample_ms
        self.position = [
            current + min(elapsed, max(-elapsed, target - current))
            for current, target in zip(self.position, self.target, strict=True)
        ]
        self.sample_ms = now_ms

    def _settings(self, notify: Notify, *, force: bool = False) -> None:
        positions = bytes(position // 100 for position in self.position)
        fields = positions + bytes((self.mode,)) + self.inflation + bytes(2) + self.awakening
        if force or fields != self.last_settings:
            notify(_NOTIFY, _status(5, fields))
            self.last_settings = fields

    def _body(self, notify: Notify) -> None:
        notify(_NOTIFY, _status(1, bytes((self.heat,)) + self.body + self.saved_body + self.body + bytes(6)))

    def _waist(self, notify: Notify) -> None:
        notify(_NOTIFY, _status(6, self.waist + self.saved_waist + self.waist))

    def _write(self, data: bytes, notify: Notify) -> None:
        if len(data) < 3 or data[0] != 0xAA:
            raise ValueError(f"invalid SHUS write {data.hex()}")
        size, opcode = data[1:3]
        payload = data[3:]
        match opcode:
            case 0xC3 if size == len(data) == 16:
                if payload[6:-1] == bytes.fromhex("f10100000001") and not reduce(xor, data[1:], 0):
                    year, month, day, hour, minute, second = payload[:6]
                    datetime(2000 + year, month, day, hour, minute, second)
                    return
            case 0xC4 if size == 5 and len(payload) == 1 and payload[0] <= 5:
                self.heat = payload[0]
                self._body(notify)
                return
            case 0xC5 if size == 6 and len(payload) == 2 and self.product == "shus_one":
                self.body = payload
                self._body(notify)
                return
            case 0xC5 if size == 8 and len(payload) == 4 and self.product in {"shus_two", "shus_three"}:
                self.body, self.waist = payload[:2], payload[2:]
                self._body(notify)
                self._waist(notify)
                return
            case 0xC7 if size == 8 and len(payload) == 6 and self.lift != "none":
                head, foot, right, shared, *tail = payload
                if (
                    tail == [0x14, 0x12] and max(head, right) <= 20 and foot == shared <= 18
                    and (self.lift == "split" or head == right)
                ):
                    self.target = [head * 100, right * 100, foot * 100, shared * 100]
                    self._settings(notify)
                    return
            case 0xC8 | 0xD1 if size == len(data) == 8:
                hour, minute, days, reserved, _ = payload
                if hour < 24 and minute < 60 and days < 128 and not reserved and not reduce(xor, data[1:], 0):
                    if opcode == 0xC8:
                        self.inflation = payload[:3]
                    else:
                        self.awakening = payload[:3]
                    self._settings(notify, force=True)
                    return
            case 0xC9 if data == _HEARTBEAT:
                return
            case 0xD8 if size == 10 and len(payload) == 6:
                if payload[0] in (0, 1, 4, 8) and payload[1:] == bytes(5):
                    self.mode = payload[0]
                    self._settings(notify, force=True)
                    return
        raise ValueError(f"invalid SHUS write {data.hex()} for {self.product}/{self.lift}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self._advance(now_ms)
        if action == "subscribe" and uuid == _NOTIFY:
            self._body(notify)
            if self.product in {"shus_two", "shus_three"}:
                self._waist(notify)
            self._settings(notify, force=True)
            self.report_ms = now_ms
        elif action == "before":
            refresh = now_ms - self.report_ms >= 4_000
            if refresh:
                self._body(notify)
                if self.product in {"shus_two", "shus_three"}:
                    self._waist(notify)
                self.report_ms = now_ms
            # Treat each command boundary as a report sample. This includes
            # the legacy probes that must stay visible even without a write.
            self._settings(notify, force=True)
        elif action == "write" and uuid == _WRITE:
            self._write(data, notify)
        elif action != "disconnect":
            raise ValueError(f"unexpected SHUS GATT {action} on {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lift == "none" and not declared and name in _LIFT_PROBES
            and error == "ServiceValidationError" and detail == _MOTION_UNAVAILABLE
        ):
            return "This setup did not select either of the app's lift layouts."
        if not declared and error == "unsupported" and not detail:
            if self.lift == "none" and name in {"preset_tv", "move_back_legs_up"}:
                return "This setup did not select either of the app's lift layouts."
            return _ABSENT_CONTROLS.get(name)
        return None


def build(route: Route) -> Recipe | None:
    product = route.entry_data.get("product_type", "shus_heat")
    lift = route.entry_data.get("shus_lift_layout", "none")
    if (
        route.bed_type != "shus" or product not in {"shus_heat", "shus_one", "shus_two", "shus_three"}
        or lift not in {"none", "whole", "split"}
    ):
        return None
    extra = {}
    if product == "shus_one":
        extra = {
            "gauge:left": method("run_gauge", 0, 50),
            "gauge:right": method("run_gauge", 1, 85),
        }
    # Two idle heartbeat intervals give the keepalive time to rearm and send.
    extra["session:unsubscribe"] = {**method("stop_notify"), "before": {"wait_ms": 10_000}}
    return Recipe(
        bed=_Shus(product, lift),
        startup=({"wait_ms": 1014},),
        blocked_hold=lift == "none",
        timed_lease=lift != "none",
        renew=(1200, 800) if lift != "none" else None,
        stop_ms=1675 if lift != "none" else None,
        extra=extra,
        observe_after=dict.fromkeys(_SCHEDULE_ACTIONS, ("settings",)),
    )
