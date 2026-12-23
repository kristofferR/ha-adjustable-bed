"""TEC MOON 1.6.1 and Shindo 1.1.0, with the unit rules of the firmware image both carry.

Key effects, level limits, the heat states and their one second changes come
from that image. The levels a program starts with and the version are synthetic.
"""

from __future__ import annotations

import json

from scripts.wire_calls import press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

WRITE = "f4320c41-5031-410f-a4c4-83743594b086"
NOTIFY = "eef9b4a7-947d-45dd-9562-622958bd2d2a"
UNIT_ID = "001122AABBCC"
_PROGRAMS = ("SELECT", "WAVE1", "WAVE2", "WAVE3", "PULSE")
_HEAT_MS = 1000


class Unit:
    """One mattress side. It acts on whole frames, and only once identified."""

    def __init__(self) -> None:
        self.pairing = False
        self.identified = False
        self.program: str | None = None
        self.last = "SELECT"
        self.levels = [2, 0, 3, 0]
        self.enabled = [True] * 4
        self.intensity = 3
        self.speed = 2
        self.remembered = 1
        self.heat = "off"
        self.changed = -_HEAT_MS
        self.pressed: list[str] = []

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.identified = False
        elif action == "write" and uuid == WRITE:
            self._heat_time(now_ms)
            notify(NOTIFY, json.dumps(self._answer(data, now_ms), separators=(",", ":")).encode())
        elif action not in ("before", "subscribe", "unsubscribe"):
            raise ValueError("Unexpected TEC MOON operation")
        return b""

    def _answer(self, data: bytes, now_ms: int) -> dict[str, object]:
        if len(data) != 240:
            raise ValueError("The unit waits for 240 bytes")
        command = json.loads(data.rstrip(b"\0"))
        name, params = command["cmd"], command.get("params")
        if name == "CHKID":
            self.identified = params == [UNIT_ID]
            return {"CHKID": {"result": "OK" if self.identified else "NOK"}}
        if name == "GETID" and self.pairing and params is None:
            return {"GETID": {"id": UNIT_ID}}
        if name == "GETID" or not self.identified:
            return _error(0)
        if name == "VERS" and params == []:
            return {"VERS": {"major": "00", "minor": "29", "commit": "abcdef"}}
        if name == "KEYP" and len(params) == 1:
            if not self._key(params[0], now_ms):
                return _error(3)
            self.pressed.append(params[0])
        elif name != "STATUS" or params != []:
            return _error(2)
        return {"STATUS": self.status()}

    def status(self) -> dict[str, object]:
        body: dict[str, object] = {}
        if self.program == "SELECT":
            body["vbr"] = {"select": {f"z{n}": level for n, level in enumerate(self.levels, 1)}}
        elif self.program:
            values = {"zd": sum(1 << n for n, on in enumerate(self.enabled) if not on)}
            if self.program != "WAVE2":
                values |= {"i": self.intensity, "s": self.speed}
            body["vbr"] = {self.program.lower(): values}
        if self.heat != "off":
            body["heat"] = {"mode": "MODE2" if self.heat == "high" else "MODE1"}
        return body | {"alarm": 0, "warnings": 0}

    def _heat_time(self, now_ms: int) -> None:
        if self.heat == "starting" and now_ms - self.changed >= _HEAT_MS:
            self.heat = "high" if self.remembered == 2 else "low"

    def _heat_key(self, name: str, now_ms: int) -> None:
        if self.heat == "off":
            if name == "H_12":
                if now_ms - self.changed < _HEAT_MS:
                    raise ValueError("The switch-off timer would cut this heat start")
                self.heat, self.changed = "starting", now_ms
        elif name == "H_OFF" or self.heat == "high":
            self.heat, self.remembered, self.changed = "off", 1, now_ms
        elif self.heat == "low":
            self.heat, self.remembered = "high", 2

    def _key(self, name: str, now_ms: int) -> bool:
        if name in ("H_12", "H_OFF"):
            self._heat_key(name, now_ms)
        elif name == "V_ONOFF":
            self.program = None if self.program else self.last
        elif name.removesuffix("_LONG").removeprefix("V_MODE_") in _PROGRAMS:
            if self.program or name.endswith("_LONG"):
                self.program = self.last = name.removesuffix("_LONG").removeprefix("V_MODE_")
        elif name in ("V_INT_UP", "V_INT_DOWN"):
            self._intensity(1 if name == "V_INT_UP" else -1)
        elif name in ("V_SPEED_UP", "V_SPEED_DOWN"):
            if self.program in ("WAVE1", "WAVE3", "PULSE"):
                self.speed = max(1, min(3, self.speed + (1 if name == "V_SPEED_UP" else -1)))
        elif name.removesuffix("_LONG") in (f"V_ZONE_{n}" for n in range(1, 5)):
            self._zone(int(name.removesuffix("_LONG")[-1]) - 1, name.endswith("_LONG"))
        else:
            return False
        return True

    def _intensity(self, step: int) -> None:
        if self.program == "SELECT":
            edge = min(self.levels) if step > 0 else max(self.levels)
            self.levels = [
                max(0, min(5, level + step)) if level == edge else level for level in self.levels
            ]
        elif self.program and self.program != "WAVE2":
            self.intensity = max(1, min(5, self.intensity + step))

    def _zone(self, index: int, hold: bool) -> None:
        if self.program == "SELECT":
            self.levels[index] = 0 if hold else (self.levels[index] + 1) % 6
            if not any(self.levels):
                self.program = None
                self.levels = [1] * 4
        elif self.program and not hold:
            self.enabled[index] = not self.enabled[index]
            if not any(self.enabled):
                self.program = None
                self.enabled = [True] * 4

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The setting in progress belongs to the lost connection."
        if error == "ServiceValidationError" and detail == "The running massage program does not have this setting.":
            return "Each program has its own settings."
        if error == "ServiceValidationError" and detail == "Start a massage program first.":
            return "Zones and intensity need a running program."
        return None


def _error(code: int) -> dict[str, object]:
    return {"err": {"code": str(code), "msg": ""}}


def build(route: Route) -> Recipe:
    def choose(name: str) -> dict:
        return set_value("select", "tec_moon_program", name)

    def zone(number: int, on: bool) -> dict:
        return set_value("switch", f"tec_moon_zone_{number}", on)

    def level(name: str, value: int) -> dict:
        return set_value("number", f"tec_moon_{name}", value)

    def heat(name: str) -> dict:
        return set_value("select", "heat_level", name)

    return Recipe(
        Unit(),
        finite=FiniteProbe(heat("low"), 1900, 600, cancel_only=True),
        extra={
            "massage:on": set_value("switch", "tec_moon_massage", True),
            "massage:off": set_value("switch", "tec_moon_massage", False),
            **{
                f"start:{name}": steps(choose("off"), choose(name))
                for name in ("detox", "relax", "pain_relief", "lymphatic", "muscle_release")
            },
            "zones": steps(zone(1, False), zone(2, False), zone(3, False), zone(1, True)),
            "levels": steps(level("intensity", 5), level("speed", 3), level("intensity", 1), level("speed", 1)),
            "switch:detox": choose("detox"),
            "zone_levels": steps(
                level("zone_1_level", 5), level("zone_3_level", 1), level("zone_3_level", 0),
                level("zone_1_level", 2), zone(2, True), zone(1, False),
            ),
            "steps": steps(press("tec_moon_intensity_up"), press("tec_moon_intensity_down")),
            **{
                f"switch:{name}": choose(name)
                for name in ("relax", "pain_relief", "lymphatic", "muscle_release")
            },
            "heat:low": heat("low"),
            "heat:high": heat("high"),
            "heat:off": heat("off"),
            "program:off": choose("off"),
        },
    )
