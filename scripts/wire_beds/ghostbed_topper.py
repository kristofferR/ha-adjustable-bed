"""GhostBed - Massage Topper 1.0.3 (2): one topper from the accepted report.

The frames and reply layouts are the report's. How a key moves its value is
synthetic: the app leaves that to the topper and only shows the result. So are
the first settings of a program and the temperature.
"""

from __future__ import annotations

import struct
from datetime import datetime

from scripts.wire_calls import method, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

WRITE = "0000ff02-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000ff01-0000-1000-8000-00805f9b34fb"
HEADER = bytes.fromhex("5198000100")
# Status mode by program key.
MODES = {5: 2, 6: 1, 7: 3, 8: 7, 9: 4, 10: 6, 11: 5}


class Topper:
    def __init__(self, *, answers_keys: bool = True) -> None:
        self.answers_keys = answers_keys
        self.subscribed = False
        self.warm_ms = 0
        self.seen_ms = 0
        self.utc: datetime | None = None
        self.off()

    def off(self) -> None:
        self.vibration = self.heat = self.mode = self.intensity = self.time = 0
        self.paused = self.power = 0

    @property
    def settings(self) -> bytes:
        return bytes(
            (
                self.vibration,
                self.heat,
                self.mode,
                self.intensity,
                self.time,
                self.paused,
                self.power,
            )
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if self.heat:
            self.warm_ms += now_ms - self.seen_ms
        self.seen_ms = now_ms
        if action == "disconnect":
            self.subscribed = False
        elif action == "subscribe" and uuid == NOTIFY:
            self.subscribed = True
        elif action == "write" and uuid == WRITE and self.subscribed:
            if (reply := self.write(data)) is not None:
                notify(NOTIFY, reply)
        elif action != "before":
            raise ValueError("Unexpected topper operation")
        return b""

    def write(self, data: bytes) -> bytes | None:
        if data[:5] != HEADER or len(data) < 7 or data[6] != len(data) - 7:
            raise ValueError("Invalid frame")
        command, body = data[5], data[7:]
        if command == 0 and not body:
            return self.status(0)
        if command == 1 and len(body) == 1 and body[0] <= 13:
            self.press(body[0])
            return self.status(1) if self.answers_keys else None
        if command == 4 and len(body) == 7:
            month, day, hour, minute, second = body[2:]
            year = int.from_bytes(body[:2], "little")
            self.utc = datetime(year, month, day, hour, minute, second)
            return HEADER + b"\x04\x01\x01"
        if command == 5 and len(body) == 7:
            vibration, heat, mode, intensity, time, paused, power = body
            if (
                vibration > 3
                or heat > 1
                or mode not in MODES.values()
                or intensity not in (1, 2, 3)
                or time not in (2, 4, 6)
                or (paused, power) != (0, 1)
            ):
                raise ValueError("Invalid program")
            self.vibration, self.heat, self.mode, self.intensity, self.time = body[:5]
            self.paused, self.power = paused, power
            return HEADER + b"\x05\x07" + self.settings
        raise ValueError("Unexpected command")

    def status(self, command: int) -> bytes:
        """0.1 degrees more for each second of heating."""
        celsius = 23.5 + self.warm_ms // 1000 / 10
        return HEADER + bytes((command, 11)) + struct.pack("<f", celsius) + self.settings

    def press(self, key: int) -> None:
        if key == 0:
            self.off()
        elif key == 1:
            self.power = 1
        elif not self.power:
            return
        elif key == 2:
            self.paused ^= 1
        elif key == 3:
            self.vibration = (self.vibration + 1) % 4
        elif key == 4:
            self.heat ^= 1
        elif key in MODES:
            if not self.mode:
                self.intensity, self.time = 1, 2
            self.mode = MODES[key]
        elif self.mode and key == 12:
            self.time = self.time % 6 + 2
        elif self.mode and key == 13:
            self.intensity = self.intensity % 3 + 1

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The interrupted steps belong to the lost connection."
        if error == "ServiceValidationError" and detail == "Turn on the massage topper first.":
            return "Off, the topper takes no key but Power. The commands after it repeat this one."
        if not declared and error == "ServiceValidationError" and detail.endswith(
            "does not support adjustable base motors or position presets."
        ):
            return "A topper has no motors, presets or memories."
        return None


def build(route: Route) -> Recipe:
    power = "ghostbed_topper_power"
    on = set_value("switch", power, True)
    extra = {"on": on}
    for name in ("sleep", "stretch", "wave", "shoulder_back", "thigh_lumbar", "legs", "meditate"):
        extra[f"program:{name}"] = set_value("select", "ghostbed_topper_program", name)
    for level in (3, 1, 2, 0):
        extra[f"vibration:{level}"] = set_value("number", "ghostbed_topper_vibration", level)
    for level in (3, 2, 1):
        extra[f"intensity:{level}"] = set_value("number", "ghostbed_topper_intensity", level)
    for minutes in (30, 10, 20):
        extra[f"timer:{minutes}"] = method("set_massage_timer", minutes)
    extra |= {
        "heating:on": set_value("switch", "ghostbed_topper_heating", True),
        "heating:again": set_value("switch", "ghostbed_topper_heating", True),
        "poll": method("async_refresh_diagnostics"),
        "heating:off": set_value("switch", "ghostbed_topper_heating", False),
        "pause": set_value("switch", "ghostbed_topper_paused", True),
        "resume": set_value("switch", "ghostbed_topper_paused", False),
        "start": method(
            "start", "shoulder_back", vibration=2, heating=True, intensity=3, minutes=20
        ),
        "off": set_value("switch", power, False),
        "start:cool": method(
            "start", "meditate", vibration=0, heating=False, intensity=1, minutes=30
        ),
        "stop": method("stop_all"),
    }
    # Several steps to one level. STOP cuts them off and turns the topper off.
    vibration = "ghostbed_topper_vibration"
    climb = steps(on, *(set_value("number", vibration, level) for level in (0, 3)))
    return Recipe(
        Topper(**route.receiver_options),
        connect=("async_on_connect",),
        extra=extra,
        finite=FiniteProbe(climb, 1100, 900),
    )
