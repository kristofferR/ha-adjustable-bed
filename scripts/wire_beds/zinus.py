"""Zinus智能 com.suta.zinus 1.0.5 (5), audited ARM64 P1 and P2 direct BLE.

The service indices, commands, gesture callbacks and timer labels come from
the report and audit. Characteristic UUIDs, text samples, notification
triggers and ordering, initial timers and link loss are synthetic. Neither
path establishes motor positions, side selection or units for timer codes.
"""

from __future__ import annotations

import re
from itertools import cycle

from scripts.wire_calls import method, press, steps

from . import Notify, Recipe, Route

_P1_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_P2_SERVICE = "0000ff00-0000-1000-8000-00805f9b34fb"
_P1_STOP = b"AT+CTRL=BOTH STOP\r\n"
_P2_STOP = bytes.fromhex("01 00 00 00 00")
_P2_TIMER = bytes.fromhex("04 00 02 00 00")
_P2_INCLINE = {0x01, 0x02, 0x10, 0x20}
_P2_MOTORS = _P2_INCLINE | {0x04, 0x08, 0x40, 0x80}
_P2_KEYS = {
    bytes.fromhex(value)
    for value in (
        "0100001000",
        "0100040000",  # Flat and light toggle
        "0100000200",
        "0100000400",
        "0100000100",  # Foot, mode, head
        "0100002000",
        "0100008000",
        "0100004000",
        "0100010000",  # M1 and M2, recall/save
        "0100000800",
        "0100200000",  # Zero gravity, recall/save
    )
}
_P1_MISSING = {
    "head_up": "head_up",
    "head_down": "head_down",
    "head_stop": "head tilt",
    "feet_up": "feet_up",
    "feet_down": "feet_down",
    "feet_stop": "head tilt",
    "lights_toggle": "light_toggle",
}
_P2_MISSING = {
    "preset_anti_snore": "anti_snore",
    "preset_tv": "tv",
    "preset_reading": "reading",
    "lights_on": "light on and off",
    "lights_off": "light on and off",
}


class Zinus:
    def __init__(self, tx: str, rx: str, *, p2: bool) -> None:
        self.tx, self.rx = tx, rx
        self.p2 = p2
        self.subscribed = False
        self.moving: bytes | None = None
        self.stops = 0
        self.active: set[bytes] = set()
        self.indicators = cycle(
            bytes.fromhex(h) for h in ("0501", "0502", "0500", "1001", "1002", "1000")
        )
        self.lost_in_motion = False
        # P2 waits out its latched hold. P1 misses the 450 ms refresh,
        # then attempts a release one 100 ms interval later.
        self.loss_deadline_ms = 1007 if p2 else 550

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            down = bytes.fromhex("0100000080") if self.p2 else b"AT+CTRL=BOTH BACK DOWN\r\n"
            self.lost_in_motion = self.moving == down and not self.stops
            self.subscribed = False
            self.moving = None
        elif action == "before":
            if self.moving:
                raise ValueError("Zinus movement ended without a complete release")
        elif action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
            if not self.p2:
                notify(self.rx, b"OK\r\n")
        elif action == "write" and self.subscribed and uuid == self.tx:
            self._write(data, notify)
        else:
            raise ValueError("Expected the selected Zinus subscription and writer in service order")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if data == (_P2_STOP if self.p2 else _P1_STOP):
            if self.moving:
                self.stops += 1
                # Back/leg cancel sends one. End + up sends a second identical
                # frame. Only the caller knows which gesture ended the hold.
                count = 5
                if self.p2:
                    count = 3 if self.moving[-1] in _P2_INCLINE else 1
                if self.stops == count:
                    self.moving = None
            return
        if self.moving and (self.p2 or self.stops or data != self.moving):
            raise ValueError("Zinus key changed or repeated before release")
        if self.p2:
            if data == _P2_TIMER:
                notify(self.rx, next(self.indicators))
            elif len(data) == 5 and data[:4] == b"\x01\0\0\0" and data[4] in _P2_MOTORS:
                self.moving, self.stops = data, 0
            elif data not in _P2_KEYS:
                raise ValueError(f"Unknown B800/B900 key {data.hex()}")
        elif re.fullmatch(rb"AT\+CTRL=BOTH (BACK|FOOT|TWO) (UP|DOWN)\r\n", data):
            self.moving, self.stops = data, 0
        elif data == b"AT+ENABLE=BEEP\r\n":
            notify(self.rx, b"one\r\ntwo\r")
            notify(self.rx, b"\n")
        elif match := re.fullmatch(
            rb"AT\+MASS=BOTH (HEAD|FOOT) (DT00|DT20|DT33|DT50|LV[0-3]0)\r\n", data
        ):
            zone, code = match.groups()
            if code == b"DT00":
                self.active.discard(zone)
            elif code.startswith(b"DT"):
                self.active.add(zone)
            elif zone not in self.active:
                raise ValueError("M666 level sent to an inactive zone")
        elif not re.fullmatch(
            rb"AT\+(MODE=BOTH (SNORE|TV|ZEROG|PILATES|READ|FLAT|M1)|SETMODE=BOTH M1|(EN|DIS)ABLE=LIGHT)\r\n",
            data,
        ):
            raise ValueError(f"Unknown M666 key {data!r}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.lost_in_motion
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped while back down was held, before release."
        if error != "ServiceValidationError":
            return None
        if (
            name == "probe:inactive_level"
            and declared
            and not self.p2
            and not self.active
            and detail == "Start the head or foot massage before cycling its mode."
        ):
            return "Both M666 timers are off. The shared level needs an active zone."
        missing = _P2_MISSING if self.p2 else _P1_MISSING
        if (
            not declared
            and (key := missing.get(name))
            and detail == f"Contract Test Bed does not support {key}."
        ):
            return f"The {'B800/B900' if self.p2 else 'M666'} panel has no {key} command."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "zinus" or route.variant not in ("m666", "b800_b900"):
        return None
    p2 = route.variant == "b800_b900"
    chars = route.layout.get("services", {}).get(_P2_SERVICE if p2 else _P1_SERVICE, ())
    if len(chars) != 2 or chars[0] == chars[1]:
        return None
    tx, rx = chars if p2 else reversed(chars)
    props = route.layout.get("properties", {})
    writer, reader = set(props.get(tx, ())), set(props.get(rx, ()))
    if (
        ("write" if p2 else "write-without-response") not in writer
        or writer & {"notify", "indicate"}
        or not reader & {"notify", "indicate"}
        or reader & {"write", "write-without-response"}
    ):
        return None
    bed = Zinus(tx, rx, p2=p2)
    extra = {"fault:link_loss": method("hold_control", "back_down", 1000)}
    if p2:
        timer = press("zinus_massage_timer")
        extra = {
            "timer:next_two": steps(timer, timer),
            **extra,
            "after_reconnect:timer": steps(timer, timer, timer),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
        }
    else:
        level = press("zinus_massage_levels")
        head, foot = press("zinus_head_timer"), press("zinus_foot_timer")
        extra.update(
            {
                "after_reconnect:levels": steps(level, level, level),
                "massage:foot_only": steps(head, head, head, level),
                "massage:timers_off": steps(foot, foot, foot),
                "probe:inactive_level": level,
            }
        )
    return Recipe(
        bed,
        renew=(1200, 800),
        loss_after_ms=375,
        extra=extra,
        observe_after_notify=() if p2 else ("text_reply_length",),
        observe_after={} if p2 else {"fault:link_loss": ("text_reply_length",)},
    )
