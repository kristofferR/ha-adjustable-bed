"""King Koil com.suta.king_koil 1.16.12 (28), P1, CONTINUATION and vectors.

One M510 link. Motion targets the selected side, alarms the saved address.
Characteristic IDs, notification timing, link loss, initial clock and alarms,
minute progression and storage by weekday/time are synthetic. DA is the
app's edit confirmation, with no proven firmware effect. No position parser.
"""

from __future__ import annotations

import datetime
import re

from scripts.wire_calls import Description, method, press, set_value, steps

from . import Notify, Recipe, Route

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_STOP = "AT+CTRL=BOTH STOP"
_MISSING = {
    "head_up": "head_up",
    "head_down": "head_down",
    "lights_on": "light",
    "lights_off": "light",
}
_MODE = "suta_king_koil_massage_mode"


class KingKoil:
    loss_deadline_ms = 450  # Next 150 ms tick after the second refresh.

    def __init__(self, tx: str, rx: str) -> None:
        self.tx, self.rx = tx, rx
        self.subscribed = False
        self.motion: str | None = None
        self.stops = 0
        self.lost_in_motion = False
        self.active: set[str] = set()
        self.date = datetime.datetime(2026, 11, 27, 9, 5)
        self.set_ms = 0
        self.alarms = {("0", "0730"): "0101", ("6", "0730"): "0101"}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_in_motion = self.motion == "AT+CTRL=BOTH BACK DOWN" and self.stops == 0
            self.subscribed = False
            self.motion = None
            self.active.clear()
        elif action == "before":
            if self.motion:
                raise ValueError("King Koil movement ended without all three release writes")
        elif action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == self.tx and self.subscribed and data.endswith(b"\r\n"):
            self._write(data[:-2].decode("ascii"), now_ms, notify)
        else:
            raise ValueError("Expected King Koil notify subscription then CRLF writes on FFF0")
        return b""

    def _write(self, command: str, now_ms: int, notify: Notify) -> None:
        if command == _STOP:
            if self.motion:
                self.stops += 1
                if self.stops == 3:
                    self.motion = None
        elif self.motion and (command != self.motion or self.stops):
            raise ValueError("King Koil key changed before release")
        elif re.fullmatch(r"AT\+CTRL=BOTH (BACK|FOOT|TWO) (UP|DOWN)", command):
            self.motion, self.stops = command, 0
        elif command == "AT+GETSYSTEM=VERSION":
            for part in (b"+OK:Ver", b"sion=1.2", b"\r", b"\n"):
                notify(self.rx, part)
        elif command == "AT+GD":
            current = self.date + datetime.timedelta(milliseconds=now_ms - self.set_ms)
            notify(self.rx, f"+OK:GD={current:%y%m%d%H%M}\r\n".encode())
        elif command == "AT+GA":
            for (day, clock), flags in sorted(self.alarms.items()):
                notify(self.rx, f"+OK:GA=0{day}{clock}{flags}\r\n".encode())
        elif match := re.fullmatch(r"AT\+SD=([0-9]{10})", command):
            self.date = datetime.datetime.strptime("20" + match[1], "%Y%m%d%H%M")
            self.set_ms = now_ms
        elif match := re.fullmatch(r"AT\+([SCD]A)=0([0-6])([0-9]{4})(0[01])", command):
            op, day, clock, loop = match.groups()
            datetime.datetime.strptime(clock, "%H%M")
            if op != "SA" and loop != "01":
                raise ValueError("CA and DA always end in 01")
            if op == "SA":
                self.alarms[day, clock] = loop + "01"
            elif op == "CA" and (day, clock) in self.alarms:
                self.alarms[day, clock] = self.alarms[day, clock][:2] + "00"
        elif match := re.fullmatch(
            r"AT\+MASS=BOTH (HEAD|FOOT) (DT00|DT20|DT33|DT50|LV[0-3]0)", command
        ):
            zone, code = match.groups()
            if code == "DT00":
                self.active.discard(zone)
            elif code.startswith("DT"):
                self.active.add(zone)
            elif zone not in self.active:
                raise ValueError("King Koil level sent to an inactive zone")
        elif command != "AT+ENABLE=BEEP" and not re.fullmatch(
            r"AT\+(?:MODE=BOTH (?:FLAT|M8|SWING)|(?:SET)?MODE=BOTH (?:M1|SNORE|TV|ZEROG))", command
        ):
            raise ValueError(f"Unknown King Koil M510 command {command!r}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.lost_in_motion
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped between back refreshes, before the next write or release."
        if error != "ServiceValidationError":
            return None
        if (
            name == "probe:inactive_mode"
            and declared
            and not self.active
            and detail == "Turn on head or foot massage before changing the massage mode."
        ):
            return "No timer is selected on the new link. A mode requires an active zone."
        if (
            not declared
            and name in _MISSING
            and detail
            == f"This trueMotion layout does not offer the {_MISSING[name]} control or the requested duration."
        ):
            return "King Koil M510 has no separate head motor or light control."
        return None


def _alarm(hour: int, minute: int, days: list[int], *, enabled: bool = True) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "weekdays": days,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "suta_king_koil" or route.variant not in (None, "auto"):
        return None
    properties = route.layout.get("properties", {})
    tx = rx = None
    for uuid in route.layout.get("services", {}).get(_SERVICE, ()):
        flags = properties.get(uuid, properties.get("*", ("write", "notify")))
        if {"write", "write-without-response"}.intersection(flags):
            tx = uuid
        if "notify" in flags:
            rx = uuid
    if not tx or not rx:
        return None
    alarms = {
        "alarm:once": _alarm(2, 45, []),
        "alarm:weekly": _alarm(23, 59, [5]),
        "alarm:disable": _alarm(23, 59, [5], enabled=False),
        "alarm:confirm": method("alarm_operation", "DA", [6], 23, 59),
        "alarm:sunday": method("alarm_operation", "SA", [0], 7, 30, "00"),
    }
    return Recipe(
        KingKoil(tx, rx),
        lease_control="back_up",
        renew=(1200, 800),
        loss_after_ms=375,
        extra={
            "massage:foot": steps(
                method("set_step", "FOOT", 1),
                *(set_value("select", _MODE, f"Mode {i}") for i in range(1, 5)),
            ),
            "massage:both": steps(
                method("set_step", "HEAD", 2),
                method("set_step", "FOOT", 2),
                set_value("select", _MODE, "Mode 2"),
            ),
            **alarms,
            "fault:link_loss": method("hold_control", "back_down", 1000),
            "after_reconnect:alarms": press("suta_king_koil_alarms"),
            "probe:inactive_mode": set_value("select", _MODE, "Mode 1"),
        },
        observe_after={
            "sync_clock": ("date_raw", "alarms_raw"),
            "button:suta_king_koil_clock": ("date_raw",),
            **dict.fromkeys(
                (
                    "button:suta_king_koil_alarms",
                    "alarm:SA",
                    "alarm:CA",
                    "alarm:DA",
                    *alarms,
                    "after_reconnect:alarms",
                ),
                ("alarms_raw",),
            ),
        },
    )
