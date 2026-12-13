"""King Koil 1.16.12 (28), P1 AT builders and CONTINUATION.md parser vectors.

The report describes app behavior. Initial settings, timer resolution and
matching a stored alarm by (day, HHmm) are simulated firmware choices.
DA is the app's edit confirmation. No firmware deletion is assumed.
"""

from __future__ import annotations

import datetime
import re

from . import Notify, Recipe, Route

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_CLOCK = "%y%m%d%H%M"


class KingKoil:
    def __init__(self, write: str, receive: str) -> None:
        self.write, self.receive = write, receive
        self.date = datetime.datetime(2026, 11, 27, 9, 5)
        self.set_ms = 0
        self.alarms = {("0", "0730"): "0101", ("6", "0730"): "0101"}
        self.zones = {"HEAD": "00", "FOOT": "00"}
        self.mode: str | None = None
        self.motor: str | None = None
        self.programmed: set[str] = set()
        self.beep = False

    def _massage(self, zone: str, code: str) -> None:
        if zone not in self.zones:
            raise ValueError("invalid massage zone")
        if code in {"DT00", "DT20", "DT33", "DT50"}:
            self.zones[zone] = code[2:]
            if all(value == "00" for value in self.zones.values()):
                self.mode = None
        elif code in {"LV00", "LV10", "LV20", "LV30"} and self.zones[zone] != "00":
            self.mode = code[2:]
        else:
            raise ValueError("unexpected mode or inactive massage zone")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.motor = None
        if action == "subscribe" and uuid != self.receive:
            raise ValueError("wrong SUTA notification route")
        if action != "write":
            return b""
        if uuid != self.write or not data.endswith(b"\r\n"):
            raise ValueError("wrong SUTA write route or terminator")
        command = data[:-2].decode("utf8")
        if command == "AT+GETSYSTEM=VERSION":
            for part in (b"+OK:Ver", b"sion=1.2", b"\r", b"\n"):
                notify(self.receive, part)
        elif command == "AT+ENABLE=BEEP":
            self.beep = True
        elif command == "AT+GD":
            current = self.date + datetime.timedelta(milliseconds=now_ms - self.set_ms)
            notify(self.receive, f"+OK:GD={current.strftime(_CLOCK)}\r\n".encode())
        elif command == "AT+GA":
            for (day, clock), flags in sorted(self.alarms.items()):
                notify(self.receive, f"+OK:GA=0{day}{clock}{flags}\r\n".encode())
        elif command.startswith("AT+SD="):
            self.date = datetime.datetime.strptime(command[6:], _CLOCK)
            self.set_ms = now_ms
        elif match := re.fullmatch(r"AT\+([SCD]A)=0([0-6])(\d{4})(0[01])", command):
            op, day, clock, loop = match.groups()
            datetime.datetime.strptime(clock, "%H%M")
            if op != "SA" and loop != "01":
                raise ValueError("CA and DA use the constant 01")
            if op != "DA":
                self.alarms[day, clock] = loop + ("01" if op == "SA" else "00")
        elif command == "AT+CTRL=BOTH STOP":
            self.motor = None
        elif re.fullmatch(r"AT\+CTRL=BOTH (BACK|FOOT|TWO) (UP|DOWN)", command):
            self.motor = command.split(" ", 1)[1]
        elif re.fullmatch(r"AT\+SETMODE=BOTH (M1|SNORE|TV|ZEROG)", command):
            self.programmed.add(command.split()[-1])
        elif re.fullmatch(r"AT\+MODE=BOTH (M1|SNORE|TV|ZEROG|FLAT|M8|SWING)", command):
            self.motor = command.split()[-1]
        elif command.startswith("AT+MASS=BOTH "):
            _, zone, code = command.split()
            self._massage(zone, code)
        else:
            raise ValueError(f"unknown AT command {command!r}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        if name == "probe:inactive_mode" and detail == "Start a massage timer before changing the massage level.":
            return "The app requires an active massage zone before selecting a mode"
        control = {"head_up": "head_up", "head_down": "head_down", "lights_on": "light", "lights_off": "light"}
        if (not declared and name in control
                and detail == f"This trueMotion layout does not offer the {control[name]} control or the requested duration."):
            return "P1 has back, foot and combined movement, no independent head motor or light"
        return None


def build(route: Route) -> Recipe:
    chars = route.layout["services"][_SERVICE]
    props = route.layout["properties"]
    write = next(c for c in reversed(chars) if {"write", "write-without-response"}.intersection(props[c]))
    receive = next(c for c in reversed(chars) if "notify" in props[c])
    alarms = {}
    for kind, days in (("once", []), ("weekly", [0, 4, 6])):
        alarm = {
            "enabled": True, "hour": 6, "minute": 45, "weekdays": days,
            "reference_time": "local_start", "record_identity": None,
        }
        alarms[f"clock_alarm:{kind}"] = {"method": "configure_alarm", "args": [{"alarm": alarm}], "kwargs": {}}
    modes = {
        key: {"steps": [
            {"method": "set_step", "args": ["HEAD", step], "kwargs": {}},
            {"method": "set_step", "args": ["FOOT", step], "kwargs": {}},
            {"method": "set_mode", "args": ["Mode 2"], "kwargs": {}},
        ]}
        for key, step in (("probe:both_zones", 2), ("probe:inactive_mode", 0))
    }
    return Recipe(
        KingKoil(write, receive), extra={**alarms, **modes},
        observe_after_notify=("date_raw", "version_raw", "response_raw"),
        observe_after=dict.fromkeys(
            ("sync_clock", "button:suta_king_koil_alarms", "alarm:SA", "alarm:CA", "alarm:DA", *alarms),
            ("alarms_raw",),
        ),
    )
