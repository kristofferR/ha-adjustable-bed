"""AirWavy 1.2 pump and amplifier, from its frozen report. Readings are synthetic."""

from __future__ import annotations

from scripts.wire_calls import method, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route
from .glamour import absent_controls

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
_LIMITS = {"VOL": 20, "VIB": 20, "BAR": 10}


class AirWavy:
    def __init__(self) -> None:
        self.levels = {"VOL": 5, "VIB": 5, "BAR": 2}
        self.target = 2
        self.ready = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.ready = False
        elif action == "subscribe" and uuid == _NOTIFY:
            self.ready = True
        elif action == "write" and uuid == _WRITE:
            if not self.ready:
                raise ValueError("write before subscription")
            self.write(data.decode("ascii"), lambda text: notify(_NOTIFY, text.encode()))
        elif action != "before":
            raise ValueError("unexpected AirWavy GATT operation")
        return b""

    def write(self, text: str, say) -> None:
        kind, separator, value = text.partition("=")
        if separator:
            if kind not in _LIMITS or str(int(value)) != value or not 0 <= int(value) <= _LIMITS[kind]:
                raise ValueError("invalid level")
            if kind == "BAR":
                self.target = int(value)
            else:
                self.levels[kind] = int(value)
                say(f"{kind}={value}")
        elif text == "BTCON":
            for name, level in self.levels.items():
                say(f"{name}:{level}")
            say("AMPON")
            say("USBACC")
            say("ABTACC")
        elif text == "PON":
            say("PUMPOK")
            while self.levels["BAR"] != self.target:
                self.levels["BAR"] += 1 if self.target > self.levels["BAR"] else -1
                say(f"BAR={self.levels['BAR']}")
            say("PUMPEND")
        elif text == "POFF":
            say("PUMPOFF")
        elif text in ("AON", "AOFF"):
            say("AMP" + text[1:])
        elif text in ("UFOR", "UBACK"):
            say("TR=Example")
        elif text not in ("USBON", "BTON", "UPLAY", "UPAUSE"):
            raise ValueError("unexpected AirWavy command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return absent_controls(name, error, declared=declared)


def build(route: Route) -> Recipe | None:
    if set(route.layout["services"].get(_SERVICE, ())) != {_WRITE, _NOTIFY}:
        return None

    def media(action: str) -> dict:
        return {"entity": "media_player", "key": "airwavy_speaker", "action": action}

    return Recipe(
        AirWavy(),
        # A STOP between the target and the pump start still ends in POFF.
        finite=FiniteProbe(set_value("number", "airwavy_target", 9), 500, 300),
        extra={
            "source": steps(method("set_source", "Bluetooth"), method("set_source", "USB")),
            "playback": steps(*(media(action) for action in ("play", "pause", "next", "previous"))),
            "pressure:same": steps(
                set_value("number", "airwavy_target", 8), set_value("number", "airwavy_target", 8)
            ),
        },
    )
