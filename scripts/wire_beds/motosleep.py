"""MotoSleep HHC models WR1140 and G, a MOTO page, legacy manual entries and Power Bob 2.0.3.

The MotoSleep report was not retained. Its HHC and legacy examples come
from docs/beds/motomotion.md and MOTOSLEEP_FRAMES in tests/motomotion_vectors.py.
Only Power Bob uses the 2026-12-03 com.HHC.PowerBob seal (2025061101).
That partial report covers ARM64 lights, status and representative non-light
commands. Every panel of both apps releases a motor with the same five writes.

Names, GATT properties, fault timing and receiver persistence are synthetic.
Power Bob starts with the report's example values. The synthetic receiver
uses 75 tokens with an alarm and 39 otherwise. On $z it returns a changed
status in two immediate fragments, also on the first request of each link.
Neither app reports positions. The synthetic MotoSleep receiver sends no status.
"""

from __future__ import annotations

import re
from functools import reduce
from operator import xor

from scripts.wire_calls import Description, cover, method, set_value

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_CHANNEL = "0000ffe1-0000-1000-8000-00805f9b34fb"
_REPORTS = "0000ffe2-0000-1000-8000-00805f9b34fb"  # MotoSleep's; Power Bob's is the channel.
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

    def __init__(self, moves: bytes, taps: bytes) -> None:
        self.moves = moves
        self.taps = taps
        self.held = b""
        self.stops = 0
        self.channel = 0

    def _key(self, key: bytes) -> None:
        if key == b"b":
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
        if self.held or self.stops:
            raise ValueError("Incomplete motor release")


class _MotoSleep(_Remote):
    def __init__(self, *, legacy: bool, wrapped: bool) -> None:
        super().__init__(
            b"KLMN" if legacy else b"KLMNpqPQ", b"O" if legacy else b"ABCDORSTUVZa"
        )
        self.legacy = legacy
        self.wrapped = wrapped
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._boundary()
        elif action == "subscribe" and uuid == _REPORTS and not self.legacy:
            self.subscribed = True
        elif action != "write" or uuid != _CHANNEL or not (self.legacy or self.subscribed):
            raise ValueError(f"Unexpected MotoSleep {action} on {uuid}")
        elif data == b"$z" and not self.legacy and not self.wrapped:
            pass  # The motion sensor timer follows. The app drops $z for wrapped names.
        elif self.wrapped and len(data) == 6 and data.startswith(b"$#$") and data.endswith(b"R\r"):
            self._key(data[3:4])
        elif not self.wrapped and len(data) == 2 and data.startswith(b"$"):
            self._key(data[1:])
        elif not self.legacy and len(data) == 19 and data.endswith(b"R\r"):
            digits = _digits(data)
            timer = digits[:5] == b"00319" and int(digits[5:]) <= 540
            if not timer and digits not in (b"0001200000", b"0001500000"):  # MainPanel sync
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


class _Moto(_Remote):
    """A binary MOTO page: one word per key, a zero word five times to release."""

    _MOVES = frozenset({1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x200})
    _TAPS = frozenset({0x8009, 0x800A, 0x800B, 0x800C, 0x800D, 0x800E, 0x8014, 0x811D, 0x811E})

    def __init__(self) -> None:
        super().__init__(b"", b"")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._boundary()
            return b""
        if action != "write" or uuid != _CHANNEL:
            raise ValueError(f"Unexpected MOTO {action} on {uuid}")
        body = data[2:6]
        if data != b"$#" + body + bytes((reduce(xor, body), 65, 13)) or body[2:] != b"\0\0":
            raise ValueError(f"Invalid MOTO frame {data!r}")
        key = int.from_bytes(body[:2])
        if not key:
            self.held = b""
            self.stops = (self.stops + 1) % 5
        elif self.stops or (self.held and body != self.held):
            raise ValueError("Changed key before release")
        elif key in self._MOVES:
            self.held = body
        elif key not in self._TAPS:
            raise ValueError(f"Unavailable MOTO key {key:#x}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


class _PowerBob(_Remote):
    loss_deadline_ms = 7

    def __init__(self, *, four_way: bool, rgb_supported: bool, alarm: bool) -> None:
        super().__init__(
            b"KLMNpqPQ" if four_way else b"KLMNPQ",
            b"ABCDORSTUVZa" if four_way else b"AORSTUVZa",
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
    name = (route.entry_data.get("ble_device_name") or "").upper()
    props = route.layout.get("properties", {}).get(_CHANNEL, ())
    # Both cancellations land between actual pulses, even with Power Bob's initial 100 ms delay.
    finite = FiniteProbe(cover("back", "open"), 550, 350)
    legacy = "HHC" not in name or len(name) < 14
    if not legacy and name[8] in "0123456789ABCD" and name[11] != "M":
        # Panels Four and WR1140 share their keys, colour page and release.
        four_way = name[8] == "4" or (name[8] == "9" and name[9] in "5678")
        if not four_way and name[8:10] != "15" and name[8] != "A":
            return None
        if not {"write-without-response", "notify"}.issubset(props):
            return None
        alarm = name[11] == "E"
        # A15 has the remote toggle even on units that ignore Mood RGB settings.
        rgb_supported = four_way and name[10] != "D"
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
            _PowerBob(four_way=four_way, rgb_supported=rgb_supported, alarm=alarm),
            startup=("async_after_connect", "await_startup"),
            finite=finite,
            extra=extra,
            loss_after_ms=3 if alarm else None,
        )
    if "write" not in props:
        return None
    if name.startswith("MOTO"):
        return Recipe(_Moto(), finite=finite)
    if not legacy and name[8] != "G" and not (name[8] == "9" and name[9] in "5678"):
        return None
    return Recipe(_MotoSleep(legacy=legacy, wrapped=legacy or name[11] == "M"), finite=finite)
