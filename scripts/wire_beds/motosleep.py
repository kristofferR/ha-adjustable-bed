"""MotoSleep 5.1.5/5.1.7 and Power Bob 2.0.3 two-way receivers.

Names, GATT properties, fault timing and receiver persistence are synthetic.
Power Bob starts with the report's example values. The synthetic receiver
uses 75 tokens with an alarm and 39 otherwise. On $z it returns a changed
status in two immediate fragments, also on the first request of each link.
Neither app reports motor positions. Binary MotoSleep publishes its 89-field
status in two fragments on subscription.
"""

from __future__ import annotations

import re
from functools import reduce
from operator import xor

from scripts.wire_calls import Description, cover, method, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_CHANNEL = "0000ffe1-0000-1000-8000-00805f9b34fb"
_REPORTS = "0000ffe2-0000-1000-8000-00805f9b34fb"  # MotoSleep's; Power Bob's is the channel.
_FALLBACK_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_FALLBACK_CHANNEL = "0000fff1-0000-1000-8000-00805f9b34fb"
_FALLBACK_REPORTS = "0000fff2-0000-1000-8000-00805f9b34fb"
_DUAL_CHANNEL = "fff1fff2-0000-1000-8000-00805f9b34fb"
_TIMER = "power_bob_motion_sensor_timer"
_CONFIGURATION = ("MOTOB0005DRNN0", (66, 48, 48, 48, 53, 68, 82, 78, 78, 48))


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
    def __init__(
        self, *, legacy: bool, wrapped: bool, name: str = "", writer: str = _CHANNEL,
        reporter: str = _REPORTS, status_on_connect: bool = False,
    ) -> None:
        taps = b"ABCDEFGHIJORSTUVWZa"
        if name[8:9] == "7":
            taps = b"CDOAUZ"
            taps += b"T" if name[13:14] == "Z" else b"Va"
            if name[12:13] != "H":
                taps += b"B"
        super().__init__(b"KLMN" if legacy else b"KLMNpqPQ", b"O" if legacy else taps)
        self.legacy = legacy
        self.wrapped = wrapped
        self.writer = writer
        self.reporter = reporter
        self.status_on_connect = status_on_connect
        self.massage_mode = name[8:9] in {"F", "G", "H"}
        self.short_tilt_down = name[8:9] == "0"
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.short_tilt_down and self.held == b"Q":
                self.held = b""
            self._boundary()
        elif action == "subscribe" and uuid == self.reporter and not self.legacy:
            self.subscribed = True
            if self.status_on_connect:
                fields = [b"00000"] * 39
                fields[24], fields[27], fields[30] = b"00001", b"00065", b"00030"
                report = b" ".join(fields) + b"R\r\n"
                notify(uuid, b"$" + report[:33])
                notify(uuid, report[33:])
        elif action != "write" or uuid != self.writer or not (self.legacy or self.subscribed):
            raise ValueError(f"Unexpected MotoSleep {action} on {uuid}")
        elif self.massage_mode and data in (
            bytes.fromhex("242382e2000060410d"), bytes.fromhex("242381290000a8410d"),
        ):
            pass
        elif data == b"$z" and not self.legacy and not self.wrapped:
            pass  # A light setting follows. The app drops $z for wrapped names.
        elif self.wrapped and len(data) == 6 and data.startswith(b"$#$") and data.endswith(b"R\r"):
            self._key(data[3:4])
        elif not self.wrapped and len(data) == 2 and data.startswith(b"$"):
            self._key(data[1:])
        elif not self.legacy and len(data) == 19 and data.endswith(b"R\r"):
            digits = _digits(data)
            timer = digits[:5] == b"00319" and int(digits[5:]) <= 540
            if not timer and digits not in (
                b"0001200000", b"0001500000", b"3304900000", b"3304900001",
            ):
                self._color(int(digits[:5]), int(digits[5:]))
        elif self.wrapped and re.fullmatch(rb"(?:\$#[MTBV][0-9]{2}\r){1,4}R\r", data):
            pass
        else:
            raise ValueError(f"Unexpected MotoSleep frame {data!r}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.wrapped
            and name.startswith(("number:motosleep_treble=", "number:motosleep_bass="))
            and error == "ServiceValidationError"
            and "Custom sound mode" in detail
        ):
            return "Treble and bass are gated after selecting Entertainment."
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
    """Accept the selected receiver's direction, release and single-press words."""

    _WRS_MOVES = frozenset({1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x200})
    _WRS_TAPS = frozenset(
        {
            0x8009,
            0x800A,
            0x800B,
            0x800C,
            0x800D,
            0x800E,
            0x8014,
            0x811A,
            0x811B,
            0x811C,
            0x811D,
            0x811E,
            0x811F,
            0x8129,
            0x812E,
            0x83A6,
            0x83A7,
        }
    )

    def __init__(self, name: str, writer: str, reporter: str) -> None:
        super().__init__(b"", b"")
        self.writer = writer
        self.reporter = reporter
        self.page = name[7] if name.startswith("MOTO") else "J"
        self.moves = {
            "9": set(range(0x9031, 0x9037)) | {5, 10, 0x50, 0xA0, 0x100, 0x200},
            "T": {4, 8},
            "J": {1, 2, 4, 5, 8, 10},
            "A": set(),
            "B": set(),
            "7": {5, 10, 0x50, 0xA0, 0x100, 0x200},
        }.get(self.page, self._WRS_MOVES)
        self.taps = {
            "9": {0x5555, 0x8009, 0x800B, 0x9089},
            "T": set(),
            "J": set(),
            "A": {0x88C4},
            "B": {0x88C4},
        }.get(self.page, self._WRS_TAPS)
        feature = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef".find(name[10])
        self.speaker = self.page != "J" and feature >= 0 and bool(feature & 8)
        self.rgb = self.page != "J" and name[9] == "D"
        self.vibration = self.page != "J" and feature >= 0 and bool(feature & 4)
        self.named_stop = feature >= 0 and bool(feature & 16)
        self.fixed_moves = {
            "1": {0x20, 0x10, 0x100, 0x200},
            "7": {5, 10, 0x50, 0xA0},
        }.get(self.page, {1, 2, 0x100, 0x200} if self.page in "023458" else self.moves)
        if self.page in "69":
            self.fixed_moves = set()
        self.alarm = self.page != "J" and name[11] == "A"
        self.headboard_light = self.page in "AB"
        self.reset_remaining: list[int] = []
        self.configuration_index = 0
        self.hhc = _MotoSleep(
            legacy=False, wrapped=name[11] == "M", writer=writer, reporter=reporter,
        ) if self.page == "J" else None

    def _status(self, notify: Notify) -> None:
        tokens = [b"000"] * 89
        tokens[18] = b"024"
        if self.page == "9":
            tokens[18:20] = [b"025", b"035"]
            tokens[25] = b"1200"
        if self.headboard_light or self.page not in "AB":
            tokens[20:23] = [b"255", b"001", b"256"]
        tokens[76:79] = [b"001", b"001", b"002"]
        tokens[88] = b"000" if self.speaker and self.vibration else b"001"
        body = b" ".join(tokens) + b"R\r\n"
        notify(self.report_target, b"$" + body[:36])
        notify(self.report_target, body[36:])

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.reset_remaining:
                raise ValueError("Incomplete factory reset")
            if self.configuration_index:
                raise ValueError("Incomplete receiver configuration")
            if self.held and not self.named_stop and int.from_bytes(self.held[:2]) not in self.fixed_moves:
                self.held = b""  # This rocker releases by ending refreshes.
            self._boundary()
            if self.hhc:
                self.hhc._boundary()
            return b""
        if action == "subscribe" and uuid == self.reporter:
            self.report_target = uuid
            if self.hhc:
                self.hhc.subscribed = True
            if self.page != "J":
                self._status(notify)
            return b""
        if action == "disconnect":
            self.held = b""
            self.stops = 0
            return b""
        if action != "write" or uuid != self.writer:
            raise ValueError(f"Unexpected MOTO {action} on {uuid}")
        if self.hhc and len(data) != 9:
            return self.hhc.respond(action, uuid, data, now_ms, notify)
        body = data[2:6]
        if len(data) != 9 or data != b"$#" + body + bytes((reduce(xor, body), 65, 13)):
            raise ValueError(f"Invalid MOTO frame {data!r}")
        key = int.from_bytes(body[:2])
        value = int.from_bytes(body[2:])
        if 0x81AB <= key <= 0x81B4:
            if (key, value) != (
                0x81AB + self.configuration_index,
                _CONFIGURATION[1][self.configuration_index],
            ):
                raise ValueError("Incorrect receiver configuration word")
            self.configuration_index = (self.configuration_index + 1) % len(_CONFIGURATION[1])
            return b""
        if self.reset_remaining:
            if value or key != self.reset_remaining.pop(0):
                raise ValueError("Invalid reset continuation")
            return b""
        if self.page != "J" and not value:
            if key == 0x6AAA:
                self.reset_remaining = [0] * 5 + [0x5555] * 4
                return b""
            if key == 0x843A:
                return b""
        if self.page in "AB" and (key, value) == (0x88C4, 0):
            self.headboard_light = not self.headboard_light
            self._status(notify)
            return b""
        if (key, value) == (0, 0) or (self.page == "9" and (key, value) == (0x9088, 1)):
            self.held = b""
            self.stops = (self.stops + 1) % 6
        elif self.stops or (self.held and body != self.held):
            raise ValueError("Changed key before release")
        elif key in self.moves and not value:
            self.held = body
        elif (
            (key in self.taps and not value)
            or (self.page == "9" and key == 0x8134 and value in (600, 1200, 1800))
            or (self.rgb and key in range(0x8122, 0x8125) and 0 <= value <= 255)
            or (self.rgb and key == 0x8133 and 0 <= value <= 7259)
            or (
                self.page in ("A", "B")
                and key in (0x8120, 0x8121)
                and value in (0, 14, 200, 255, 2000)
            )
            or (self.speaker and not value and (key == 0x8129 or 0x88B8 <= key <= 0x88C3))
            or (
                self.page in "0245789"
                and not value
                and key
                in (
                    *range(0x8214, 0x8218),
                    *range(0x82DC, 0x82E0),
                    *range(0x8340, 0x8344),
                    *range(0x8408, 0x840C),
                    *range(0x8412, 0x8416),
                )
            )
            or (self.alarm and key == 0x8444 and 1 <= value <= 1441)
        ):
            pass
        else:
            raise ValueError(f"Unavailable MOTO key {key:#x}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "head_up" and self.page in "ABTJ" and error == "unsupported" and not declared:
            return "This page has no separately labelled head actuator."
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
    if route.bed_type != "motosleep" or route.variant not in (None, "auto"):
        return None
    services = route.layout.get("services", {})
    original_name = route.entry_data.get("ble_device_name") or ""
    name = original_name.upper()
    legacy = "HHC" not in name or len(name) < 14
    power_bob = not legacy and name[8] in "0123456789ABCD" and name[11] != "M"
    if _DUAL_CHANNEL in services.get(_FALLBACK_SERVICE, ()):
        writer = reporter = _DUAL_CHANNEL
    elif (
        (name.startswith("MOTO") or not (legacy or power_bob))
        and _FALLBACK_REPORTS in services.get(_FALLBACK_SERVICE, ())
    ):
        writer, reporter = _FALLBACK_CHANNEL, _FALLBACK_REPORTS
    elif _CHANNEL in services.get(_SERVICE, ()):
        writer = _CHANNEL
        reporter = _CHANNEL if power_bob else _REPORTS
    else:
        return None
    props = route.layout.get("properties", {}).get(writer, ())
    # Both cancellations land between actual pulses, even with Power Bob's initial 100 ms delay.
    finite = FiniteProbe(cover("back", "open"), 550, 350)
    if power_bob and name[8] != "7":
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
    if ("write-without-response" if power_bob else "write") not in props:
        return None
    if name.startswith("MOTO") or name[8:9] == "J":
        bed = _Moto(original_name, writer, reporter)
        return Recipe(
            bed,
            blocked_hold=bed.page in "AB",
            stop_ms=350 if bed.page not in "AB" else None,
            omit_undeclared_prefixes=("memory_",),
            extra=(
                {
                    "alarm:next_wake": {
                        "method": "configure_alarm",
                        "args": [
                            {
                                "alarm": {
                                    "enabled": True,
                                    "hour": 7,
                                    "minute": 30,
                                    "weekdays": [],
                                    "reference_time": "local_start",
                                    "record_identity": None,
                                }
                            }
                        ],
                        "kwargs": {},
                    },
                }
                if bed.alarm
                else {}
            )
            | (
                {
                    "settings:configure_receiver": method("configure_receiver", _CONFIGURATION[0]),
                }
                if bed.page == "0"
                else {}
            ),
        )
    periodic = not legacy
    return Recipe(
        _MotoSleep(
            legacy=legacy, wrapped=legacy or name[11] == "M", name=name, writer=writer,
            reporter=reporter, status_on_connect=periodic and not power_bob and name[8:9] != "J",
        ),
        finite=None if periodic else finite,
        stop_ms=350 if periodic else None,
        omit_undeclared_prefixes=("memory_",) if not legacy else (),
        extra={
            f"sound:custom_{channel}": steps(
                set_value("select", "motosleep_sound_mode", "custom"),
                set_value("number", f"motosleep_{channel}", 16),
            )
            for channel in ("treble", "bass")
        }
        if not legacy and name[11] == "M"
        else {},
    )
