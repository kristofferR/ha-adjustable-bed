"""Majestic Home 1.0.4 (10400), frozen GATT, product and protocol tables E9–E14.

The four manual selections and the empty picker share six transport choices.
The receiver's clock availability, alarm storage, light state, link loss and
travel are synthetic. V1 motor numbers, status and sampling cadence illustrate
the parser, without claiming physical axes, angle units or unsolicited reports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_beds._richmat_layouts import Link, endpoint
from scripts.wire_calls import Description, method

_CLOCK = {"FARM", "JLRM"}
_TAPS = bytes.fromhex("31 3c 45 66 46 69 2e 2b 2f 2c 99 9a 9b 9d 9e 9f 3a 38 39 5e 5f 63 61")
_KEYS = {
    "none": b"",
    "JHRN": bytes.fromhex("29 2a 31"),
    "JGRN": bytes.fromhex("24 25 26 27 29 2a 31 2e 2b"),
    "FARM": bytes.fromhex("24 25 26 27 29 2a 98 9c") + _TAPS,
    "JLRM": bytes.fromhex("24 25 26 27 3f 40") + _TAPS,
}
_MOTORS = {
    0x24: (1,),
    0x25: (-1,),
    0x26: (2,),
    0x27: (-2,),
    0x29: (1, 2),
    0x2A: (-1, -2),
    0x3F: (3,),
    0x40: (-3,),
}
_NO_LINK = ("ConnectionError", "Good Vibe Sleep session changed")
_REFUSAL = {
    "error": "ValueError",
    "detail": "Good Vibe Sleep requires its selected write and notify characteristics",
}
_HEAD = {"head_up", "head_down", "back_up", "back_down"}
_FEET = {"feet_up", "feet_down", "legs_up", "legs_down"}
_JHRN_LINK_PROBES = _FEET | {
    "head_stop",
    "back_stop",
    "legs_stop",
    "feet_stop",
    "stop_all",
    "cover:legs_open",
    "cover:legs_close",
    "cover:legs_stop",
    "hold_foot_up",
    "hold_foot_down",
    "stop:legs_open",
    "stop:legs_close",
    "button:majestichome_flat",
}


def _seal(body: bytes) -> bytes:
    return body + bytes([sum(body) & 255])


@dataclass
class MajesticHome:
    loss_deadline_ms: ClassVar[int] = 207  # First tick, 7 ms write, then the next tick.
    product: str
    link: Link
    clock: bool
    refusal: dict[str, str] | None = None
    phase: str = "subscribe"
    held: int | None = None
    positions: dict[int, int] = field(default_factory=lambda: dict.fromkeys((1, 2, 3), 20000))
    last_tick: int = 0
    last_sample: int = 0
    lost_moving: bool = False
    light: bool = False
    alarms: dict[int, bytes] = field(default_factory=dict)
    probes: int = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None or (not self.refusal and self.phase != "ready"):
                raise ValueError("Missing Majestic Home STOP or incomplete startup or clock")
        elif self.refusal:
            raise ValueError("Traffic on a rejected Majestic Home link")
        elif action == "disconnect":
            self.lost_moving = self.held is not None
            self.held = None
            self.probes = 0
            self.phase = "subscribe"
        elif action == "subscribe" and uuid == self.link.rx and self.phase == "subscribe":
            self.phase = "exit"
        elif action == "write" and uuid == self.link.tx and self.phase != "subscribe":
            self._write(data, now_ms, notify)
        else:
            raise ValueError("Unexpected Majestic Home GATT operation")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        nordic = self.link.name == "n1"
        if not (nordic and len(data) == 1) and (
            len(data) < 5 or data[0] != 0x6E or _seal(data[:-1]) != data
        ):
            raise ValueError("Invalid Majestic Home framing or checksum")
        if self.phase == "exit":
            if data.hex() != ("00" if nordic else "6e02010071"):
                raise ValueError("Expected ExitLimit after subscription")
            self.phase = "epoch" if self.product in _CLOCK else "query"
            return
        if self.held is None and self.product in _CLOCK:
            if self.phase == "epoch" or data.startswith(bytes.fromhex("6e0c20080201")):
                if (
                    self.phase not in ("epoch", "ready")
                    or len(data) != 12
                    or data[1:6] != bytes.fromhex("0c20080201")
                ):
                    raise ValueError("Expected clock epoch and offset")
                self.phase = "boot_calendar" if self.phase == "epoch" else "calendar"
                return
            if self.phase in ("boot_calendar", "calendar"):
                if len(data) != 13 or data[1:6] != bytes.fromhex("0d20080301"):
                    raise ValueError("Expected calendar after epoch")
                self.phase = "query" if self.phase == "boot_calendar" else "ready"
                return
        probe = data.hex() == ("01" if nordic else "6e08010178")
        if self.phase == "query" or (self.held is None and probe):
            if not probe:
                raise ValueError("Expected clock probe")
            self.phase = "ready"
            self.probes += 1
            if self.clock:
                notify(self.link.rx, bytes.fromhex("6e09010078"))
            return
        if self.held is None and self.clock and data[2:4] == b"\x20\x05":
            self._alarm(data, notify)
        elif nordic and len(data) == 1:
            self._key(data[0], now_ms, notify)
        elif not nordic and len(data) == 5 and data[1:3] == b"\x01\x00":
            self._key(data[3], now_ms, notify)
        else:
            raise ValueError("Unexpected Majestic Home packet or side")

    def _alarm(self, data: bytes, notify: Notify) -> None:
        if data.hex() == "6e0820050100009c":
            for fields in self.alarms.values():
                # Requests put length before 20. List reports put it after 20.
                notify(self.link.rx, _seal(bytes.fromhex("6e200d050102") + fields))
        elif len(data) == 13 and data[1:6] == bytes.fromhex("0d20050101"):
            number, reserved, hour, minute, preset, _ = data[6:-1]
            if not (
                1 <= number <= 7
                and reserved == 0
                and hour < 24
                and minute < 60
                and preset in (0x45, 0x46, 0x2E, 0x2F)
            ):
                raise ValueError("Invalid Majestic Home alarm fields")
            self.alarms[number] = data[6:-1]
        elif len(data) == 8 and data[1:6] == bytes.fromhex("0820050201") and data[6] in self.alarms:
            del self.alarms[data[6]]
        else:
            raise ValueError("Invalid Majestic Home alarm request")

    def _key(self, code: int, now_ms: int, notify: Notify) -> None:
        if self.held is not None and code not in (self.held, 0x6E):
            raise ValueError("Majestic Home command changed without STOP")
        if code != 0x6E and code not in _KEYS[self.product]:
            raise ValueError("Unknown key for this Majestic Home layout")
        if code == 0x3C:
            self.light = not self.light
            notify(self.link.rx, _seal(bytes.fromhex("6e200903010200") + bytes([self.light])))
        if code not in _MOTORS and self.held is None:
            return
        key = self.held if self.held is not None else code
        axes = _MOTORS[key]
        if self.product == "JHRN":  # 29/2a are foot overrides here.
            axes = (axes[-1],)
        elapsed = now_ms - self.last_tick if self.held is not None else 0
        sample = self.held is None or code == 0x6E or now_ms - self.last_sample >= 400
        for direction in axes:
            axis = abs(direction)
            value = self.positions[axis] + (10 if direction > 0 else -10) * elapsed
            self.positions[axis] = min(50000, max(0, value))
            if sample:
                selector = 0x30 | axis << 2 | (code != 0x6E)
                notify(
                    self.link.rx, _seal(bytes([0x6E, 0x90, selector, self.positions[axis] // 1000]))
                )
        if sample:
            self.last_sample = now_ms
        self.held = None if code == 0x6E else code
        self.last_tick = now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal and self.product == "JHRN":
            if name == "connect" and self.refusal == {"error": error, "detail": detail}:
                return "Majestic Home requires Write even when Write Without Response is available"
            if name in _JHRN_LINK_PROBES and (error, detail) == _NO_LINK:
                return "JHRN has no active session after the writer was rejected"
        if name == "fault:link_loss" and self.lost_moving and (error, detail) == _NO_LINK:
            return "The link dropped between delivered motion and the next refresh"
        if (
            name == "alarm:new"
            and not self.clock
            and self.probes == 2
            and self.product in _CLOCK
            and error == "timeout"
            and detail == "The requested Majestic Home settings were not received"
        ):
            return "The receiver withheld the alarm menu on both clock probes"
        if error != "ValueError":
            return None
        if (
            name == "sync_clock"
            and self.product not in _CLOCK
            and detail == "This bed model has no clock"
        ):
            return "Only FARM and JLRM have clock presets"
        if detail == "This control is unavailable for the selected Majestic Home product":
            if self.product == "none" and name in _HEAD | _FEET:
                return "The unselected product has no motor controls"
            if self.product == "JHRN" and name in _HEAD:
                return "JHRN only moves the foot"
        if (
            self.product == "JLRM"
            and name in {"massage_head_0", "massage_foot_0"}
            and detail == "This Majestic Home model has no such massage level"
        ):
            return "JLRM offers levels 1 to 3 and All Off, without separate zone off keys"
        return None


def _request(operation: str, **fields: object) -> Description:
    return {"service": "majestichome.request", "data": {"operation": operation, **fields}}


def build(route: Route) -> Recipe | None:
    if route.bed_type != "majestichome" or route.variant is None or route.variant not in _KEYS:
        return None
    link = endpoint(route)
    if not link:
        return None
    clock = route.variant in _CLOCK and route.receiver_options.get("clock", True) is True
    bed = MajesticHome(route.variant, link, clock)
    if "write" not in route.layout["properties"][link.tx]:
        bed.refusal = _REFUSAL
        return Recipe(bed)
    if route.variant == "none":
        return Recipe(bed, blocked_hold=True)
    extra: dict[str, Description] = {}
    if route.variant in _CLOCK:
        extra["alarm:new"] = _request(
            "new",
            number=1,
            hour=7,
            minute=30,
            preset="memory_1",
            weekdays=[0, 1, 2, 3, 4],
            enabled=True,
        )
        if clock:
            extra["alarm:disable"] = _request("toggle", number=1, enabled=False)
            extra["alarm:read"] = _request("list")
            extra["alarm:delete"] = _request("delete", number=1)
            extra["alarm:empty"] = _request("list")
    control = "foot_up" if route.variant == "JHRN" else "head_up"
    loss = route.receiver_options.get("link_loss")
    if loss:
        down = "foot_down" if route.variant == "JHRN" else "head_down"
        extra["fault:link_loss"] = method("hold_control", down, 1000)
        extra["fault:recovered"] = method("hold_control", down, 600)
    return Recipe(
        bed,
        lease_control=control,
        renew=(1200, 800),
        stop_ms=1275,
        extra=extra,
        loss_after_ms=150 if loss else None,
    )
