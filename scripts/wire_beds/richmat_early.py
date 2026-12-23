"""The five early Richmat remote apps, from their accepted 2026-12-22 reports.

AppRMControl 18.2.5, Bailey's Bed Control 2.1.2, INNOVA 1.0.0, LP 2.0.0 and
W.Silver Products 1.1.0. ``tests/fixtures/richmat_early/keys.json.gz`` lists each
layout's keys as the reports print them, bare and framed. The receiver takes
only those, the release, BERM and THRM's announcement and the alarm frames.

The apps read no position, motor, massage or light state, so there is none here.
That the bed has an alarm, and its immediate replies, are synthetic. The apps
find their service by position: the generic services come first in the layouts.
"""

from __future__ import annotations

import gzip
import json
from functools import cache
from pathlib import Path

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

BED_TYPES = ("richmat_classic_apps",)
_KEYS = Path(__file__).parents[2] / "tests/fixtures/richmat_early/keys.json.gz"
# The first two apps have one connection type, no notifications and no alarm.
_BARE_ONLY = frozenset({"appinnova", "lp"})
_APPS = _BARE_ONLY | {"apprmcontrol", "baileys", "w_silver"}
_HELLO = bytes.fromhex("6e02010071")
_ALARM_QUERY = bytes.fromhex("6e08010178")
_ALARM_AVAILABLE = bytes.fromhex("6e09010078")
_ALARM_SET = bytes.fromhex("6e07010177")
_ALARM_CLEARED = bytes.fromhex("6e07010278")
# Preset codes, massage alone, and TV, anti-snore and zero gravity with massage.
_ALARM_CODES = frozenset({0x45, 0x46, 0x58, 0x5D, 0x77, 0x78, 0x79})
# The presets, memories and light each sampled remote prints, by the probe that asks for it.
_PRINTED = {
    ("apprmcontrol", "V4RM"): "flat zero_g anti_snore tv memory_1 memory_2 light",
    ("apprmcontrol", "I1RM"): "flat zero_g anti_snore tv memory_1 memory_2 light",
    ("apprmcontrol", "ZR50"): "flat zero_g anti_snore tv lounge memory_1 memory_2 light",
    ("baileys", "6BRM"): "",
    ("baileys", "BERM"): "flat zero_g tv lounge light",
    ("baileys", "VARM"): "flat zero_g anti_snore light",
    ("appinnova", "U3RM"): "flat lounge memory_1 memory_2 light",
    ("appinnova", "MLRM"): "flat zero_g anti_snore memory_1 light",
    ("lp", "GVRM"): "flat zero_g tv lounge light",
    ("lp", "ONRM"): "flat light",
    ("w_silver", "U3RM"): "flat zero_g anti_snore lounge memory_1 light",
    ("w_silver", "VRRM"): "flat memory_1 light",
    ("w_silver", "I5RM"): "flat zero_g anti_snore memory_1 memory_2 light",
    ("w_silver", "D0RM"): "flat zero_g anti_snore memory_1 memory_2 light",
}
_PROBES = {
    **{f"preset_{name}": name for name in ("flat", "zero_g", "anti_snore", "tv", "lounge")},
    **{f"memory_{verb}_{slot}": f"memory_{slot}" for verb in ("recall", "program") for slot in (1, 2)},
    **dict.fromkeys(("lights_toggle", "lights_on", "lights_off"), "light"),
}


def _alarm(wake: str, *, massage: bool, enabled: bool) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled, "hour": 6, "minute": 45, "weekdays": [], "slot": 1,
                "wake_action": wake, "massage": massage and enabled, "confirm_custom_position": False,
                "reference_time": "local_start", "record_identity": None,
            }
        },
    )


@cache
def _frozen() -> dict[str, dict[str, list[list[str | None]]]]:
    return json.loads(gzip.decompress(_KEYS.read_bytes()))


class EarlyBed:
    def __init__(self, app: str, layout: str, write: str, reply: str, *, framed: bool) -> None:
        printed = _PRINTED.get((app, layout))
        self.printed = None if printed is None else printed.split()
        # AppRMControl's ZR50 recalls memory 2 on press and on release, so it cannot save it.
        self.recall_only = {"memory_program_2"} if (app, layout) == ("apprmcontrol", "ZR50") else set()
        self.write = write
        self.reply = reply
        self.framed = framed
        self.listens = app not in _BARE_ONLY
        self.keys = {key[1] if framed else key[0] for key in _frozen()[app][layout]} - {None}
        self.release = "6e01006edd" if framed else "6e"
        self.announced = layout in ("BERM", "THRM")
        self.subscribed = self.greeted = self.pressed = False
        self.alarm_minutes: int | None = None
        self.alarm: tuple[int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe":
            if uuid != self.reply or not self.listens:
                raise ValueError("this app does not listen here")
            self.subscribed = True
        elif action == "disconnect":
            self.subscribed = self.greeted = self.pressed = False
            self.alarm_minutes = None
        elif action == "read":
            raise ValueError("these apps never read a characteristic")
        elif action == "write":
            if uuid != self.write:
                raise ValueError("write on the wrong characteristic")
            self._write(data, notify)
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.framed and self.subscribed and not self.greeted:
            if data != _HELLO:
                raise ValueError("a framed bed is greeted first")
            self.greeted = True
        elif data.hex() == self.release:
            self.pressed = False
        elif data.hex() in self.keys:
            self.pressed = True
        elif data == b"m" and self.announced and not self.framed and not self.pressed:
            pass
        elif self.subscribed and len(data) == 5 and sum(data[:4]) & 0xFF == data[4]:
            self._alarm(data, notify)
        else:
            raise ValueError(f"not a key of this remote: {data.hex()}")

    def _alarm(self, data: bytes, notify: Notify) -> None:
        kind, low, high = data[1:4]
        if data == _ALARM_QUERY:
            notify(self.reply, _ALARM_AVAILABLE)
        elif kind == 5 and high == 0:
            self.alarm_minutes = low
        elif kind == 6 and self.alarm_minutes is not None:
            minutes, code = low * 256 + self.alarm_minutes, high
            self.alarm_minutes = None
            if minutes > 1439 or bool(minutes) != bool(code) or code and code not in _ALARM_CODES:
                raise ValueError("not an alarm the app can set")
            self.alarm = (minutes, code) if minutes else None
            notify(self.reply, _ALARM_SET if minutes else _ALARM_CLEARED)
        else:
            raise ValueError("unknown setting")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        wanted = _PROBES.get(name)
        if (
            wanted is not None
            and self.printed is not None
            and (wanted not in self.printed or name in self.recall_only)
            and (not declared or name in self.recall_only)
            and error == "ServiceValidationError"
            and detail == f"Contract Test Bed does not support {wanted}."
        ):
            return "This remote prints no such key"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant not in _APPS:
        return None
    app, layout = str(route.variant), str(route.entry_data["product_type"])
    first, second = list(route.layout["services"].values())[2][:2]
    bare = app in _BARE_ONLY or "write" in route.layout["properties"][second]
    write, reply = (second, first) if bare else (first, second)
    # Only V4RM can add massage to its alarm.
    wake = {"V4RM": "zero_g", "ZR50": "tv"}.get(layout)
    extra = {}
    if wake is not None:
        for name in ("set", "cancel"):
            extra[f"alarm:{name}"] = _alarm(wake, massage=layout == "V4RM", enabled=name == "set")
    return Recipe(
        EarlyBed(app, layout, write, reply, framed=not bare),
        connect=("async_on_connect",),
        renew=(1200, 800),
        extra=extra,
        observe_after=dict.fromkeys(extra, ("alarm_capable", "alarm_stored")),
    )
