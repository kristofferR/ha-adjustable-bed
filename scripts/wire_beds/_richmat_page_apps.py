"""Richmat's eight download-page remotes and Genesis Control, from their accepted reports.

iLift 1.0.0, ZaoZuo 1.0.0, Fule 1.0.0, Brentwood 1.0, Platinum by MLILY 1.0.1,
Dezzen 1.0, MIKA 1.0.1, OHKAWA 1.0.0 and Genesis Control 4.2. ``tests/fixtures/richmat_page_apps/keys.json.gz``
lists each remote's keys as the reports print them, with the older codes some send
alone. The receiver takes only those, their end code and the settings frames.

The apps read no position, motor, massage or light level, so there is none here. That
the bed has an alarm, a light, an aroma lamp and a self test, the light's state, the test's
results and the immediate replies are synthetic.

Genesis Control sends no start frame, wakes BERM's one-byte box before every key, and frames
the keys of its newer remotes on every connection.
"""

from __future__ import annotations

import gzip
import json
from functools import cache
from pathlib import Path

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route
from ._richmat_layouts import ALL_OFF

_KEYS = Path(__file__).parents[2] / "tests/fixtures/richmat_page_apps/keys.json.gz"
_FRAMED = "0000fee9-0000-1000-8000-00805f9b34fb"
_SERIAL = "0000fff0-0000-1000-8000-00805f9b34fb"
_LINKS = {
    _FRAMED: ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601"),
    _SERIAL: (
        "0000fff2-0000-1000-8000-00805f9b34fb", "0000fff1-0000-1000-8000-00805f9b34fb",
    ),
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e": (
        "6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
    ),
}
APPS = frozenset(
    {"ilift", "zaozuo", "fule", "brentwood", "platinum", "dezzen", "mika", "ohkawa", "genesis"}
)
# The reports' tab table, for the sampled remotes.
_TABS = {"BTRM": 3, "J7RM": 2, "KTRM": 3}
# Whole frames from a remote's own page or slider, on every connection.
_PAGES = {
    "Y6RM": {0x5E, 0x5F, 0x61, 0x63},
    "D1RM": {0x5E, 0x5F, 0x61, 0x63},
    "D9RM": {0x8B, 0x5F, 0x61, 0x63},
}
# Codes the voice button sends on the remotes that have one.
_VOICE_REMOTES = {"OSRM", "W0RM", "W3RM", "W9RM", "WARM", "YJRM"}
_VOICE_APPS = {"ilift", "zaozuo", "fule", "brentwood", "platinum"}
_VOICE = {0x24, 0x25, 0x26, 0x27, 0x58, 0x59, 0x45, 0x46, 0x2E, 0x2F, 0x30, 0x31, 0x47}
# The preset each sampled remote wakes with, and its code.
_ALARMS = {
    ("ilift", "A9RM"): ("zero_g", 0x45),
    ("zaozuo", "YMRM"): ("tv", 0x58),
    ("brentwood", "YGRM"): ("zero_g", 0x45),
    ("platinum", "XVRM"): ("memory_2", 0x2F),
    ("dezzen", "Y6RM"): ("anti_snore", 0x46),
    ("mika", "FFRM"): ("flat_sleep", 0xF6),
    ("ohkawa", "LQRM"): ("wake_up", 0x85),
    ("genesis", "Y6RM"): ("anti_snore", 0x46),
}
# Head and foot motors, both massage zones, light and USB, then each part's result.
_SELF_TEST = "6e21000202010195"
_RESULTS = tuple(
    bytes((0x6E, 0x22, part, state, (0x90 + part + state) & 0xFF))
    for part, state in ((0x24, 1), (0x26, 1), (0x4C, 1), (0x4E, 2), (0x3C, 1), (0x76, 0))
)
_END = 0x6E


@cache
def _frozen() -> dict[str, dict[str, dict]]:
    return json.loads(gzip.decompress(_KEYS.read_bytes()))


class PageRemote:
    """One receiver that knows only the keys of its remote."""

    def __init__(self, app: str, layout: str, write: str, reply: str, *, framed: bool) -> None:
        page = _frozen()[app][layout]
        self.app, self.layout, self.write, self.reply, self.framed = app, layout, write, reply, framed
        self.genesis = app == "genesis"
        # The lumbar memory key's zero in place of a sum ends it.
        self.lumbar = any(key[1] == "92" for key in page["keys"])
        self.wakes = self.genesis and layout == "BERM" and not framed
        self.codes = {
            int(code, 16)
            for press, short, old, long, _name in page["keys"]
            for code in (
                (old if old and not framed else short),
                long if framed else page.get("old_long", {}).get(long, long),
            )
            if code
        }
        if app in _VOICE_APPS and layout in _VOICE_REMOTES:
            self.codes |= _VOICE
        if layout == "U3RM":
            self.codes |= {0x3F, 0x40, 0x41, 0x42, 0x71, 0x72}
        if self.genesis:
            # The colour page's own key.
            self.codes.add(0x75)
        self.alarms = {int(code, 16) for code in page["alarms"]}
        self.wake, self.wake_code = _ALARMS.get((app, layout), (None, None))
        assert self.wake_code is None or self.wake_code in self.alarms
        self.tabs = _TABS.get(layout, 1)
        self.subscribed = self.started = self.awake = self.testing = False
        self.pressed: tuple[int, int] | None = None
        self.lamp = True
        self.settings: dict[int, tuple[int, int]] = {}
        self.alarm_low: int | None = None
        self.alarm: tuple[int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = self.started = self.awake = self.testing = False
            self.pressed = self.alarm_low = None
        elif action == "subscribe":
            if uuid != self.reply:
                raise ValueError("wrong notification characteristic")
            self.subscribed = True
        elif action == "write":
            if uuid != self.write or not self.subscribed:
                raise ValueError("write on the wrong characteristic, or before subscribing")
            self._write(data, notify)
        elif action != "before":
            raise ValueError(f"the apps never {action} here")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.genesis and data == bytes.fromhex("6e02010071"):
            raise ValueError("this app sends no start frame")
        if self.lumbar and data == bytes.fromhex("6e01009200"):
            if self.pressed != (0, 0x92):
                raise ValueError("the lumbar memory key was not held")
            self.pressed = None
        elif self.wakes and data == b"\x6d":
            self.awake = True
        elif self.framed and not self.started and not self.genesis:
            if data != bytes.fromhex("6e02010071"):
                raise ValueError("a framed bed is started first")
            self.started = True
        elif not self.framed and len(data) < 3:
            # Memory 4 is two characters to Genesis Control's older boxes.
            self._key(0, int.from_bytes(data))
        elif len(data) in (5, 10) and all(
            data[i] == 0x6E and sum(data[i : i + 4]) & 0xFF == data[i + 4]
            for i in range(0, len(data), 5)
        ):
            self._frame(data, notify)
        else:
            raise ValueError(f"not a frame of this app: {data.hex()}")

    def _key(self, tab: int, code: int) -> None:
        if tab >= self.tabs:
            raise ValueError("this remote has no such tab")
        if self.wakes and not self.awake and code not in (_END, 0x75):
            raise ValueError("this box is woken before a key")
        if code == _END:
            self.pressed = None
            self.awake = False
        elif code not in self.codes and code != ALL_OFF:
            raise ValueError(f"not a key of {self.layout}: {code:02x}")
        else:
            if code == 0x3C and self.pressed != (tab, code):
                self.lamp = not self.lamp
            self.pressed = (tab, code)

    def _frame(self, data: bytes, notify: Notify) -> None:
        kind, a, b = data[1:4]
        if self.alarm_low is not None and kind != 6:
            raise ValueError("the alarm's second frame is missing")
        if kind == 1:
            if a == 0 and b in _PAGES.get(self.layout, ()) and not self.genesis:
                return
            if not self.framed:
                raise ValueError("this bed takes its keys as one byte")
            self._key(a, b)
        elif (kind, a, b) == (8, 1, 1) and self.alarms:
            notify(self.reply, bytes.fromhex("6e09010078"))
        elif (kind, a, b) == (0x0A, 0, 1):
            notify(self.reply, bytes.fromhex("6e0e00037f" if self.lamp else "6e0e00017d"))
        elif (kind, a, b) == (0x1A, 0, 0):
            notify(self.reply, bytes.fromhex("6e1a000189"))
        elif (kind, a, b) == (0x21, 0, 0) and self.genesis:
            notify(self.reply, bytes.fromhex(_SELF_TEST))
        elif (kind, a, b) in ((0x22, 1, 1), (0x22, 0xFF, 1)) and self.genesis:
            self.testing = a == 1
            for result in _RESULTS if self.testing else ():
                notify(self.reply, result)
        elif kind == 5 and b == 0 and self.alarms:
            self.alarm_low = a
        elif kind == 6 and self.alarm_low is not None:
            minutes, self.alarm_low = a * 256 + self.alarm_low, None
            if minutes > 1440 or b != (self.wake_code if minutes else 0):
                raise ValueError("not an alarm of this capture")
            self.alarm = (minutes, b) if minutes else None
            notify(self.reply, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        elif kind == 0x0B and self._lamp_time(a * 256 + b) or (
            kind in (0x1B, 0x1C, 0x1D) and a == 0 and 1 <= b <= (12 if kind == 0x1D else 60)
        ):
            self.settings[kind] = (a, b)
        elif kind == 0x0C and a == 0xFF and len(data) == 10 and data[6] == 0x0D:
            self.settings[kind] = (b, data[7] * 256 + data[8])
            self.lamp = any((b, data[7], data[8]))
        else:
            raise ValueError(f"unknown setting {data.hex()}")

    def _lamp_time(self, seconds: int) -> bool:
        if self.app == "ohkawa":
            return seconds == 0xFFFF or 60 <= seconds <= 900 and seconds % 60 == 0
        if self.genesis:
            return seconds == 0xFFFF or 1 <= seconds <= 900
        return seconds <= 300

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def _alarm(wake: str, enabled: bool) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled, "hour": 6, "minute": 45, "weekdays": [],
                "wake_action": wake if enabled else "none", "time_provided": True,
                "reference_time": "local_start", "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe:
    app, layout = str(route.variant), str(route.entry_data["product_type"])
    service = next(service for service in _LINKS if service in route.layout["services"])
    write, reply = _LINKS[service]
    framed = not service.startswith("6e400001")
    if app == "genesis":
        framed = service == _FRAMED or _frozen()[app][layout]["framed"]
    bed = PageRemote(app, layout, write, reply, framed=framed)
    extra = {}
    if bed.wake is not None:
        extra = {"alarm:set": _alarm(bed.wake, True), "alarm:cancel": _alarm(bed.wake, False)}
    return Recipe(bed, renew=(1200, 800), extra=extra)
