"""RMT-Relax v1.202202101448 (47), 芝华仕智能床-Z系 v1.202112141512 (15) and 博蕊斯 V1.0 (3).

``tests/fixtures/relax_remote.json`` holds the frozen model tables of the three
reports: motors, page commands and settings of every company ID. The bed checks
serials, gesture timing and the commands its model's page offers.

Synthetic: the storage bed's password, the reply latency and the serial in the
reply, and the write properties. No app parses any other notification, so the
bed reports nothing else. The bed's own light and massage timeouts are not
modelled.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from scripts import wire_calls

from . import Notify, Recipe, Route, gatt_properties
from .cheerssleep import RX, SERVICE, TX, SynData, p1_fields

BED_TYPES = ("rmt_relax", "cheers_relax", "gerbrsi")
_TABLES = Path(__file__).resolve().parents[2] / "tests/fixtures/relax_remote.json"
_WHITE = 0xFFFFFF00
_STOP = 0x0001
_FLAT = 0x0111
_LIGHT = 0x0501
_PASSWORD_WINDOW_MS = 300_000
_CONTROL_ERROR = "Choose a control, value and duration this model supports."


@cache
def _tables() -> dict[str, Any]:
    return json.loads(_TABLES.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Gesture:
    """What each app does with Up and Down."""

    refresh_ms: int | None
    release_ms: tuple[int, ...]


_GESTURES = {
    "rmt_relax": Gesture(None, (120,)),
    "cheers_relax": Gesture(100, (0, 20, 40)),
    "gerbrsi": Gesture(None, (0, 20, 40)),
}


class Remote(SynData):
    def __init__(self, app: str, number: str, *, password: int = 123456) -> None:
        self.app = app
        self.number = number
        row = _tables()[app]["models"][number]
        self.axes: list[list[int]] = row["axes"]
        self.motion = {code: axis for axis in self.axes for code in axis[:2]}
        codes = row["codes"]
        # GERBRSI pages fix a parameter with each command; the others send zero.
        self.taps = {tuple(c) if isinstance(c, list) else (c, 0) for c in codes}
        self.led: bool = row.get("led", False)
        self.clocks: bool = row.get("clocks", False)
        self.color = app == "gerbrsi" and any(code == _LIGHT for code, _ in self.taps)
        self.timed = any(code == 0x210 for code, _ in self.taps)
        # Up, Stop and Down are taps on this page, with no Flat.
        self.storage = app == "rmt_relax" and not codes
        self.flat = (_FLAT, 0) in self.taps
        self.screen_four = row.get("screen") == "Four"
        self.locked: bool = row.get("password", False)
        self.password = password
        self.subscribed = False
        self.command = 1
        self.cached = 0
        self.settings = 1
        self.held: int | None = None
        self.moved_at = 0
        self.release: list[int] = []
        self.release_code = _STOP
        self.saving: int | None = None
        self.light_parameter = 0xFFFFFF80 if self.color else 0xFFFFFFFF
        self.clock: tuple[int, int] | None = None
        self.forcing: tuple[int, int] | None = None
        self.target: int | None = None
        self.memory: dict[int, int | None] = {}
        self.lost_during_hold = False
        # A lost link shows at the next repeat, or when the one-second hold releases.
        gesture = _GESTURES[app]
        self.loss_deadline_ms = 200 if gesture.refresh_ms else 1000 + gesture.release_ms[0]

    # Presses end in this burst, unless screen Four's Up sends one own stop.
    def _burst(self, held: int) -> tuple[int, tuple[int, ...]]:
        up, _down, stop = self.motion[held]
        if self.app == "cheers_relax":
            if self.screen_four and held == up:
                return stop, (120,)
            return _STOP, _GESTURES[self.app].release_ms
        return stop, _GESTURES[self.app].release_ms

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._boundary()
        elif action == "subscribe" and uuid == RX and self.app != "gerbrsi":
            self.subscribed = True
        elif action == "disconnect":
            self.lost_during_hold = self.held is not None
            self.held, self.subscribed = None, False
            self.release = []
        elif action == "write" and uuid == TX and (self.subscribed or self.app == "gerbrsi"):
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected GATT operation {action} on {uuid}")
        return b""

    def _end_flat(self) -> None:
        # Flat sends the all-motors Down once and never stops it. RMT-Relax and
        # GERBRSI send the same bytes for a held Down, which a STOP then ends.
        if self.held == _FLAT and self.flat and self.app != "cheers_relax":
            self.held = None

    def _boundary(self) -> None:
        self._end_flat()
        if self.held is not None:
            raise ValueError("a press ended without its STOP")
        if self.release and len(self.release) != self.release_size:
            raise ValueError("incomplete release burst")
        if self.saving is not None or self.clock is not None or self.forcing is not None:
            raise ValueError("incomplete setting")
        self.release = []

    release_size = 0

    def _write(self, data: bytes, now: int, notify: Notify) -> None:
        serial, kind, code, value = p1_fields(data)
        if kind == 3:
            self._end_flat()
            self._setting(serial, code, value, now, notify)
            return
        if kind != 1:
            raise ValueError(f"unsupported frame type {kind}")
        press = self._serial(serial, code)
        if code in self.motion and value == 0 and press:
            self._press(code, now)
        elif self._is_stop(code) and value == 0:
            self._stop(code, now)
        else:
            self._tap(code, value, now)

    def _is_stop(self, code: int) -> bool:
        return any(code == axis[2] for axis in self.axes) or code == _STOP

    def _serial(self, serial: int, code: int) -> bool:
        """Check the app's counter; return whether a motor code can be a press."""
        if self.app == "gerbrsi":
            self.command += 1
            expected = [self.command]
            press = True
        elif self.app == "rmt_relax":
            expected = [self.command]
            self.command += 1
            press = not self.storage
        else:
            # A tap takes the counter, then counts. A hold counts first, once per code.
            held = self.command + (code != self.cached)
            tap = code not in self.motion and not self._is_stop(code)
            if not tap and serial == held % 256:
                self.command, self.cached = held, code
                return True
            if self._is_stop(code) and serial == (self.command + 1) % 256:
                # A separate Stop never repeats the last release's serial.
                self.command += 1
                self.cached = code
                return True
            expected = [self.command]
            self.command += 1
            press = False
        if serial not in {number % 256 for number in expected}:
            raise ValueError(f"wrong serial for {code:04x}: {serial}, expected {expected}")
        return press

    def _press(self, code: int, now: int) -> None:
        if code != self.held:
            self._end_flat()
        if self.release and len(self.release) != self.release_size:
            raise ValueError("a press interrupted a release burst")
        self.release = []
        refresh = _GESTURES[self.app].refresh_ms
        if self.held is not None and (
            refresh is None or code != self.held or now - self.moved_at != refresh
        ):
            raise ValueError("unexpected motor refresh")
        self.held, self.moved_at, self.target = code, now, code

    def _stop(self, code: int, now: int) -> None:
        if self.held is not None:
            expected, offsets = self._burst(self.held)
            if code != expected or now - self.moved_at < offsets[0]:
                raise ValueError("the release does not match the held motor")
            self.held = None
            self.release, self.release_size, self.release_code = [now], len(offsets), code
            return
        if self.release and len(self.release) < self.release_size:
            if code != self.release_code or now - self.release[-1] != 20:
                raise ValueError("release STOPs must be 20 ms apart")
            self.release.append(now)
            return
        if code != _STOP:
            raise ValueError("a motor STOP without a press")
        self.release, self.release_code = [now], code
        self.release_size = len(_GESTURES[self.app].release_ms)

    def _tap(self, code: int, value: int, now: int) -> None:
        self._end_flat()
        if self.held is not None or self.release and len(self.release) != self.release_size:
            raise ValueError("a tap interrupted a movement")
        if self.forcing is not None and code != self.forcing[0]:
            raise ValueError("expected the massage strength")
        if self.clock is not None and code != self.clock[0]:
            raise ValueError("expected the clock's function")
        if code == 0x050F and self.saving is not None:
            if now - self.saving < 500 or value != self.light_parameter:
                raise ValueError("Save must repeat the shown light 500 ms after its time")
            self.saving = None
        elif self.saving is not None:
            raise ValueError("expected the light save")
        elif self.storage and code in self.motion and value == 0:
            self.target = code
        elif code == _LIGHT and self.led and value & 0xFFFFFF00 == _WHITE:
            self.light_parameter = value
        elif code == _LIGHT and self.color:
            # The palette sends no color with a channel at zero.
            if not all(value >> shift & 0xFF for shift in (8, 16, 24)):
                raise ValueError("a color channel is zero")
            self.light_parameter = value
        elif self.clocks and self._clock(code, value, now):
            pass
        elif (code, value) not in self.taps:
            raise ValueError(f"model {self.number} has no command {code:04x} with {value}")
        elif self.timed and 0x201 <= code <= 0x209:
            zone = (code - 0x201) // 3
            self.forcing = ((0x211, 0x212, 0x210)[zone], now + (200, 200, 100)[zone])
        elif self.forcing is not None:
            if now < self.forcing[1]:
                raise ValueError("the massage strength came too soon")
            self.forcing = None
        elif 0x310 <= code <= 0x315:
            slot = (code - 0x310) // 2
            if code % 2:
                self.target = self.memory.get(slot)
            else:
                self.memory[slot] = self.target
        elif code in {_FLAT, 0x380} or 0x301 <= code <= 0x304:
            self.target = code

    def _clock(self, code: int, value: int, now: int) -> bool:
        if code in {0x410, 0x413} and value < 86_400:
            self.clock = (code + 1, now + 150)
        elif code in {0x411, 0x414}:
            if self.clock is None or now < self.clock[1]:
                raise ValueError("the clock's function must follow its time by 150 ms")
            functions = {3} if code == 0x414 else {0, 1, 2, 4}
            if value & 0xFF not in functions or not 0 < value >> 8 < 128:
                raise ValueError("unknown clock function or weekdays")
            self.clock = None
        elif code not in {0x412, 0x415} or value:
            return False
        return True

    def _setting(self, serial: int, code: int, value: int, now: int, notify: Notify) -> None:
        if code == 0x1101 and (self.led or self.color) and 10 <= value <= 120:
            if serial != (0 if self.app == "gerbrsi" else self.settings % 256):
                raise ValueError(f"wrong setting serial {serial}")
            self.settings += 1
            self.saving = now
            return
        if not self.locked or code not in {0xF000, 0xF002}:
            raise ValueError(f"unsupported setting {code:04x}")
        if serial != self.command % 256:
            raise ValueError(f"wrong password serial {serial}")
        self.command += 1
        if code == 0xF002:
            accepted = now < _PASSWORD_WINDOW_MS
            if accepted:
                self.password = value
        else:
            accepted = value == self.password
        notify(RX, bytes((serial, 0x81, 3 if accepted else 4, 0xF0, 0, 0, 0, 0)))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if name == "fault:link_loss" and self.lost_during_hold and "Connect" in error:
                return "The link dropped while the back motor was held."
            if name == "alarm:never_repeat" and error == "ServiceValidationError":
                return "The app sends no clock without a weekday."
            if name == "alarm:sleep_action" and error == "ServiceValidationError":
                return "The sleep clock always sends one function."
            if name == "password:wrong" and error == "ServiceValidationError":
                return "The storage bed refuses a wrong password."
            return None
        codes = {code for code, _ in self.taps}
        if (error, detail) == ("ValueError", "This memory slot is unavailable"):
            return None if 0x311 in codes else "This page has no memory buttons."
        if (error, detail) != ("ServiceValidationError", _CONTROL_ERROR):
            return None
        part, _, direction = name.rpartition("_")
        if direction in {"up", "down"} and part in {"head", "back", "legs", "feet"}:
            return "No motor of this model moves only that part."
        missing = {
            "preset_flat": (_FLAT, "The storage page has Up, Stop and Down, but no Flat."),
            "preset_zero_g": (0x303, "This page has no zero gravity button."),
            "preset_tv": (0x302, "This page has no TV button."),
            "preset_anti_snore": (0x301, "This page has no anti-snore button."),
            "massage_off": (0x200, "This page has no massage."),
            "lights_off": (0x500, "This page has no light off command."),
            "lights_on": (0x500, "This page has no separate light on command."),
            "lights_toggle": (_LIGHT, "This page has no lamp button."),
            "light_color": (0x500, "This model has no color light."),
        }
        if name == "preset_anti_snore" and 0x380 in codes:
            return "This page labels the command Deep sleep."
        if name in missing and (missing[name][0] not in codes or name == "lights_toggle"):
            return missing[name][1]
        return None


def _alarm(
    slot: int,
    *,
    wake_action: str = "none",
    massage: bool = False,
    enabled: bool = True,
    weekdays: tuple[int, ...] = (0, 3),
) -> wire_calls.Description:
    return wire_calls.method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 2,
                "minute": 40,
                "slot": slot,
                "weekdays": list(weekdays),
                "wake_action": wake_action,
                "massage": massage,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def _extra(bed: Remote, options: Mapping[str, Any]) -> dict[str, wire_calls.Description]:
    extra: dict[str, wire_calls.Description] = {}
    if bed.clocks:
        extra |= {
            "alarm:wake": _alarm(1, wake_action="backrest", massage=True),
            "alarm:wake_motor": _alarm(1, wake_action="backrest"),
            "alarm:wake_massage": _alarm(1, massage=True),
            "alarm:wake_quiet": _alarm(1),
            "alarm:wake_off": _alarm(1, enabled=False),
            "alarm:sleep": _alarm(2),
            "alarm:sleep_off": _alarm(2, enabled=False),
            "alarm:sleep_action": _alarm(2, massage=True),
            "alarm:never_repeat": _alarm(1, weekdays=()),
        }
    if bed.led or bed.color:
        extra["light:save"] = wire_calls.steps(
            wire_calls.set_value("number", "relax_remote_light_time", 30),
            wire_calls.press("relax_remote_save_light"),
        )
    if bed.color:
        extra["light:color_and_level"] = wire_calls.method(
            "lights_on_rgb", {"tuple": [18, 0, 86]}, 120
        )
    if bed.timed:
        extra["massage:stronger"] = wire_calls.steps(
            wire_calls.set_value("select", "relax_remote_foot_massage", "mode_2"),
            wire_calls.set_value("number", "relax_remote_foot_force", 3),
            wire_calls.method("massage_off"),
        )
    if bed.locked:
        extra |= {
            "password:enter": wire_calls.method("send_password", "123456", change=False),
            "password:wrong": wire_calls.method("send_password", "654321", change=False),
            "password:change": wire_calls.method("send_password", "012345", change=True),
            "password:new": wire_calls.method("send_password", "012345", change=False),
        }
    if options.get("drop_hold"):
        extra["fault:link_loss"] = wire_calls.method("hold_control", "back_up", 1000)
        extra["after_reconnect:flat"] = wire_calls.method("preset_flat")
    return extra


def build(route: Route) -> Recipe | None:
    number = route.variant
    if route.bed_type not in BED_TYPES or number is None:
        return None
    if number not in _tables()[route.bed_type]["models"]:
        return None
    services = route.layout.get("services", {})
    if not {TX, RX}.issubset(services.get(SERVICE, ())):
        return None
    if not {"write", "write-without-response"}.intersection(gatt_properties(route.layout, TX)):
        return None
    bed = Remote(route.bed_type, number)
    drop_hold = route.receiver_options.get("drop_hold") is True
    return Recipe(
        bed,
        timed_lease=True,
        renew=(1200, 800),
        loss_after_ms=155 if drop_hold else None,
        extra=_extra(bed, route.receiver_options),
    )
