"""MotoSleep 5.1.5 HHC WR1140, legacy manual entries and Power Bob 2.0.3.

The MotoSleep report was not retained. Its HHC and legacy examples come
from docs/beds/motomotion.md and MOTOSLEEP_FRAMES in tests/motomotion_vectors.py.
Only Power Bob uses the 2026-12-03 com.HHC.PowerBob seal (2025061101).
That partial report covers ARM64 lights, status and representative non-light
commands. The guide supplies panel-specific release rules.

Names, GATT properties, fault timing and receiver persistence are synthetic.
Power Bob starts with the report's example values. The synthetic receiver
uses 75 tokens with an alarm and 39 otherwise. On $z it returns a changed
status in two immediate fragments, also on the first request of each link.
Neither app reports positions. MotoSleep has no status replies.
"""

from __future__ import annotations

import re
from functools import reduce
from operator import xor

from scripts.wire_calls import Description, cover, method, set_value

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_CHANNEL = "0000ffe1-0000-1000-8000-00805f9b34fb"
_TIMER = "power_bob_motion_sensor_timer"


def _digits(data: bytes) -> bytes:
    digits = data[2:-7]
    if not data.startswith(b"$#") or not digits.isdigit() or not data.endswith((b"R\r", b"A\r")):
        raise ValueError(f"Invalid numeric frame {data!r}")
    checksum = reduce(xor, (digit - ord("0") for digit in digits))
    if data[-7:-2] != b"%05d" % checksum:
        raise ValueError(f"Invalid digit XOR in {data!r}")
    return digits


class _Remote:
    """Track refreshes and complete five-write releases across command boundaries."""

    def __init__(self, moves: bytes, taps: bytes, *, release: bool) -> None:
        self.moves = moves
        self.taps = taps
        self.release = release
        self.held = b""
        self.stops = 0
        self.channel = 0

    def _key(self, key: bytes) -> None:
        if key == b"b" and self.release:
            self.held = b""
            self.stops = (self.stops + 1) % 5
        elif self.stops or (self.held and key != self.held):
            raise ValueError("Changed key before release")
        elif key in self.moves:
            self.held = key
        elif key not in self.taps:
            raise ValueError(f"Unavailable key {key!r}")

    def _color(self, register: int, level: int) -> None:
        if register != 315 + self.channel or level > 120:
            raise ValueError("Expected RGB registers in order with levels 0 to 120")
        self.channel = (self.channel + 1) % 3

    def _boundary(self) -> None:
        if self.channel:
            raise ValueError("Incomplete RGB update")
        if self.release and (self.held or self.stops):
            raise ValueError("Incomplete motor release")
        self.held = b""  # A15 ends a move by ending refreshes.


class _MotoSleep(_Remote):
    def __init__(self, *, legacy: bool, wrapped: bool) -> None:
        super().__init__(
            b"KLMN" if legacy else b"KLMNpqPQ", b"O" if legacy else b"ABCDORSTUVZa", release=True
        )
        self.legacy = legacy
        self.wrapped = wrapped

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._boundary()
        elif action != "write" or uuid != _CHANNEL:
            raise ValueError(f"Unexpected MotoSleep {action} on {uuid}")
        elif self.wrapped and len(data) == 6 and data.startswith(b"$#$") and data.endswith(b"R\r"):
            self._key(data[3:4])
        elif not self.wrapped and len(data) == 2 and data.startswith(b"$"):
            self._key(data[1:])
        elif not self.legacy and len(data) == 19 and data.endswith(b"R\r"):
            digits = _digits(data)
            if digits not in (b"0001200000", b"0001500000"):  # MainPanel sync on/off
                self._color(int(digits[5:]), int(digits[:5]))
        else:
            raise ValueError(f"Unexpected MotoSleep frame {data!r}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.legacy
            and not declared
            and name in ("memory_recall_1", "memory_program_1")
            and error == "ValueError"
            and detail == "Unsupported memory slot: 1"
        ):
            return "The legacy two-axis remote has Flat but no memory slots."
        return None


class _PowerBob(_Remote):
    loss_deadline_ms = 7

    def __init__(self, *, wr1140: bool, rgb_supported: bool, alarm: bool) -> None:
        super().__init__(
            b"KLMNpqPQ" if wr1140 else b"KLMNPQ",
            b"ABCDORSTUVZa" if wr1140 else b"AORSTUVZa",
            release=wr1140,
        )
        self.rgb_supported = rgb_supported
        self.rgb = [120, 60, 0]
        self.timer = 540
        self.alarm = ("06", "45", "2") if alarm else None
        self.subscribed = False
        self.lost_link = False
        self.last_report = b""

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._boundary()
        elif action == "disconnect":
            self.lost_link = True
            self.subscribed = False
            self.last_report = b""
            self.held = b""
            self.stops = self.channel = 0
        elif action == "subscribe" and uuid == _CHANNEL:
            self.subscribed = True
        elif action != "write" or uuid != _CHANNEL or not self.subscribed:
            raise ValueError(f"Expected a subscribed Power Bob writer, got {action} on {uuid}")
        elif data == b"$z":
            self._report(notify)
        elif len(data) == 2 and data.startswith(b"$"):
            self._key(data[1:])
        else:
            self._setting(data)
        return b""

    def _setting(self, data: bytes) -> None:
        digits = _digits(data)
        if data.endswith(b"A\r"):
            # No separators or zero padding, so the local time can be ambiguous.
            if self.alarm is None or not re.fullmatch(
                rb"(?:2[0-3]|1?[0-9])(?:[1-5]?[0-9]){2}1100", digits
            ):
                raise ValueError("Unexpected Power Bob clock")
            return
        if len(digits) != 10:
            raise ValueError("Expected ten setting digits")
        register, level = int(digits[:5]), int(digits[5:])
        if register == 319 and level <= 540:
            self.timer = level
        elif self.rgb_supported and register in (315, 316, 317):
            self._color(register, level)
            self.rgb[register - 315] = level
        elif self.alarm is not None and re.fullmatch(
            rb"(?:[01][0-9]|2[0-3])[0-5][0-9]00(?:0017|0118|0219)", digits
        ):
            self.alarm = digits[:2].decode(), digits[2:4].decode(), chr(digits[7])
        else:
            raise ValueError(f"Unavailable Power Bob setting {digits!r}")

    def _report(self, notify: Notify) -> None:
        if self.alarm is None:
            tokens = ["0"] * 39
            start, timer = 18, 30
        else:
            tokens = ["0"] * 75
            tokens[8], tokens[9], tokens[11] = self.alarm
            start, timer = 28, 54
        tokens[start : start + 3] = map(str, self.rgb)
        tokens[timer] = str(self.timer)
        report = " ".join(tokens).encode() + b"\r"
        if report != self.last_report:
            notify(_CHANNEL, b"$")
            notify(_CHANNEL, report)
            self.last_report = report

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_link
            and self.alarm is not None
            and declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The synthetic link drops during the light key write, before delivery."
        return None


def _alarm(strength: int) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": bool(strength),
                "time_provided": bool(strength),
                "weekdays": [],
                "reference_time": "local_start",
                "record_identity": None,
                **({"hour": 6, "minute": 30, "massage_intensity": strength} if strength else {}),
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if (
        route.bed_type != "motosleep"
        or route.variant not in (None, "auto")
        or _CHANNEL not in route.layout.get("services", {}).get(_SERVICE, ())
    ):
        return None
    name = route.entry_data.get("ble_device_name") or ""
    props = route.layout.get("properties", {}).get(_CHANNEL, ())
    # Both cancellations land between actual pulses, even with Power Bob's initial 100 ms delay.
    finite = FiniteProbe(cover("back", "open"), 550, 350)
    if "HHC" in name and len(name) == 14:
        wr1140 = name[8] == "9" and name[9] in "5678"
        if not wr1140 and name[8:10] != "15" and name[8] != "A":
            return None
        if not {"write-without-response", "notify"}.issubset(props):
            return None
        alarm = name[11] == "E"
        # A15 has the remote toggle even on units that ignore Mood RGB settings.
        rgb_supported = wr1140 and name[10] != "D"
        extra = {f"number:{_TIMER}=30": set_value("number", _TIMER, 30)}
        if rgb_supported:
            extra["light:blue"] = method("set_light_color", (0, 0, 255))
        if alarm:
            extra.update(
                {
                    "alarm:strength_1": _alarm(1),
                    "alarm:strength_2": _alarm(2),
                    "fault:link_loss": method("lights_toggle"),
                    "light:after_reconnect": method("lights_toggle"),
                    "alarm:off": _alarm(0),
                }
            )
        return Recipe(
            _PowerBob(wr1140=wr1140, rgb_supported=rgb_supported, alarm=alarm),
            startup=("async_after_connect", "await_startup"),
            finite=finite,
            extra=extra,
            loss_after_ms=3 if alarm else None,
        )
    name = name.upper()
    if "write" not in props or name.startswith("MOTO"):
        return None
    legacy = "HHC" not in name
    if not legacy and not (len(name) > 18 and name[16] == "9" and name[18] in "5678"):
        return None
    return Recipe(_MotoSleep(legacy=legacy, wrapped=legacy or name[22:23] == "M"), finite=finite)
