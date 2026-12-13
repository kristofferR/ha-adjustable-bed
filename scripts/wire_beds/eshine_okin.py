"""eShine 1.1.8 (22), accepted repair 002, P1 constant and notification vectors.

The app establishes selectors, packet literals and the fields of the two
reports. Initial values, immediate query replies, one light toggle per press,
timer/level cycling and alarm persistence are synthetic receiver behavior.
The app has no measured position report.
"""

from __future__ import annotations

import datetime

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_STOP = "05020000000000"
_LIGHT = "05020002000000"
_TILT = {"05020000001000", "05020000002000"}
_HELD = {
    "05020000000100", "05020000000200", "05020000000400", "05020000000800",
    "05020800000000", "05020000100000", "05020000200000", "05020000400000",
    "05020000800000", "05020800100000", _LIGHT, *_TILT,
}


class Eshine:
    def __init__(self, product: str) -> None:
        self.comfort = product != "eshine_e2000"
        self.tilt = product == "eshine_e5000"
        self.pressed: str | None = None
        self.subscribed = False
        self.light = self.comfort
        self.wave, self.head, self.foot = 2, 3, 1
        self.until = 0
        self.alarm = bytes.fromhex("a50c0e00000000000001")  # ALARM-PARSE-ZERO-ON-NORMALIZED

    def _state(self, now_ms: int) -> bytes:
        seconds = max(0, self.until - now_ms + 999) // 1000
        return (
            bytes.fromhex("a50b0e00") + seconds.to_bytes(2, "big")
            + bytes((self.wave, self.head, self.foot, 0, 0, 0, 0, self.light))
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe":
            if uuid != _NOTIFY:
                raise ValueError("wrong eShine status characteristic")
            self.subscribed = True
        elif action in {"unsubscribe", "disconnect"}:
            self.subscribed = False
            self.pressed = None
        elif action == "write":
            if uuid != _WRITE or not self.subscribed:
                raise ValueError("expected eShine UART subscription before commands")
            self._command(data, now_ms, notify)
        return b""

    def _command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        frame = data.hex()
        if frame == _STOP:
            self.pressed = None
        elif frame in _HELD:
            if (frame in _TILT and not self.tilt) or (frame == _LIGHT and not self.comfort):
                raise ValueError("control absent on this eShine product")
            if self.pressed not in (None, frame):
                raise ValueError("new eShine press before release")
            if frame == _LIGHT and self.pressed is None:
                self.light = not self.light
            self.pressed = frame
        elif frame == "00b0":
            notify(_NOTIFY, self._state(now_ms))
        elif frame == "00c0":
            notify(_NOTIFY, self.alarm)
        elif len(data) == 9 and data[:2] == b"\x07\x04":
            local = datetime.datetime(2000 + data[2], data[3], data[4], data[6], data[7], data[8])
            if local.isoweekday() != data[5]:
                raise ValueError("inconsistent eShine clock weekday")
        elif frame == "070500000000000000":
            self.alarm = bytes.fromhex("a50c0e00000000000000")
        elif len(data) == 9 and data[:2] == b"\x07\x05" and data[6:] == b"\x00\x01\x01":
            day, preset, hour, minute = data[2:6]
            if day not in (1, 2, 4, 8, 16, 32, 64) or preset not in (1, 9, 8):
                raise ValueError("expected a one-day eShine alarm")
            if (preset == 8 and not self.comfort) or hour >= 24 or minute >= 60:
                raise ValueError("invalid eShine alarm choice")
            self.alarm = bytes.fromhex("a50c0e00") + data[2:6] + b"\x00\x01"
        elif not self.comfort:
            raise ValueError("invalid E2000 command")
        elif frame == "05020200000000":
            self.until = 0
        elif frame == "05020000010000":
            self.until = now_ms + 600_000
        elif frame == "05020000020000":
            bucket = max(0, self.until - now_ms + 599_999) // 600_000
            self.until = now_ms + (bucket % 3 + 1) * 600_000
        elif frame == "05020000080000":
            self.head = (self.head + 1) % 4
        elif frame == "05020000040000":
            self.foot = (self.foot + 1) % 4
        elif frame == "05021000000000" and now_ms < self.until:
            self.wave = self.wave % 4 + 1
        else:
            raise ValueError("unexpected eShine command or disabled wave")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ValueError":
            return None
        if not self.tilt and name in {"pillow_up", "pillow_down"} and not declared:
            if detail == "Head Tilt is only exposed by E5000":
                return "Only E5000 has the Head Tilt buttons"
        if not self.comfort:
            if name in {"lights_toggle", "lights_on", "lights_off"} and not declared:
                if detail == "E2000 has no Night Light control":
                    return "E2000 has no Night Light"
            if name in {"massage_toggle", "massage_off", "massage_mode_step"} and declared:
                if detail == "E2000 has no massage controls":
                    return "E2000 has no massage tab"
        elif name == "massage_mode_step" and declared:
            if detail == "Refresh massage state and enable massage before changing the wave":
                return "The preceding Off disabled wave changes. Probe again with massage active"
        return None


def build(route: Route) -> Recipe | None:
    if route.variant not in {"eshine_e2000", "eshine_e30003100", "eshine_e5000"}:
        return None
    bed = Eshine(route.variant)
    extra = {}
    if bed.comfort:
        extra["probe:active_wave"] = method("massage_mode_step")
    for preset in ("zero_g", "flat", "massage", "off"):
        if preset == "massage" and not bed.comfort:
            continue
        extra[f"probe:alarm_{preset}"] = method(
            "configure_clock_alarm", enabled=preset != "off", weekdays=[], hour=3, minute=0,
            preset=preset if preset != "off" else "flat",
        )
    return Recipe(bed, extra=extra)
