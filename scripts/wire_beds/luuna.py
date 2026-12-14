"""Luuna + 2.0.1 (com.richmat.luuna), Rise V1RM and Rise Pro Light FDRN.

The repaired report's variant inventory, CONTINUATION, vectors and continuation
vectors give the menus, startup order, configuration frames and exact replies.
Properties, immediate reply timing, stored settings and the link loss are
synthetic. Both receivers announce the light to exercise the product gate.
No calibrated motor feedback is consumed by these menus. Release ends the
refresh stream, with no STOP frame or assumed physical stopping time.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route
from ._richmat_layouts import Link, endpoint

_EXIT = bytes.fromhex("6e02010071")
_CALENDAR = bytes.fromhex("6e200d080301")
_NAME = bytes.fromhex("6e2008060300009f")
_CLOCK = bytes.fromhex("6e08010178")
_LIGHT = bytes.fromhex("6e0a000179")

# FDRN adds pillow, lumbar, massage and TV but lacks JVRM's second memory.
_MOTION = bytes.fromhex("24 25 26 27")
_TAPS = bytes.fromhex("31 46 69 45 66 2e 2b")
_EXTRA_MOTION = bytes.fromhex("41 42 3f 40")
_EXTRA_TAPS = bytes.fromhex("4c 4e 48 5e 5f 63 61 58 64 75")


def _checked(data: bytes) -> bool:
    return data[0] == 0x6E and sum(data[:-1]) & 255 == data[-1]


class Luuna:
    """One selected product. A reconnect must establish its own subscription."""

    loss_deadline_ms = 207  # Two writer ticks with one completed synthetic write.

    def __init__(self, link: Link, *, light: bool) -> None:
        self.link = link
        self.light = light
        self.motion = _MOTION + (_EXTRA_MOTION if light else b"")
        self.taps = _TAPS + (_EXTRA_TAPS if light else b"")
        self.subscribed = False
        self.startup: list[bytes] = []
        self.last_ms = -100
        self.held: int | None = None
        self.lost_during_refresh = False
        self.low: int | None = None
        self.alarm: tuple[int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.lost_during_refresh = self.held is not None
            self.held = self.low = None
            self.startup.clear()
            self.last_ms = -100
        elif action == "subscribe" and uuid == self.link.rx and not self.subscribed:
            self.subscribed = True
            self.startup = [_EXIT, _CALENDAR, _NAME, _CLOCK, _LIGHT]
        elif action == "before":
            if self.startup or self.low is not None:
                raise ValueError("Incomplete Luuna initialization or alarm")
            self.held = None
        elif action == "write" and uuid == self.link.tx and self.subscribed:
            if now_ms - self.last_ms < 100:
                raise ValueError("Luuna writes require a 100 ms tick")
            self._write(data, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("Unexpected Luuna GATT operation")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        compact = self.link.name == "n1"
        if self.startup:
            probe = self.startup[0]
            # Both Nordic checks are 01. The query schedule distinguishes them.
            expected = probe[3:4] if compact and probe in (_EXIT, _CLOCK, _LIGHT) else probe
            if probe == _CALENDAR:
                self._sync(data)
            elif data != expected:
                raise ValueError("Unexpected Luuna startup order")
            elif probe == _NAME:
                notify(self.link.rx, bytes.fromhex("6e200c06030300524d2d41b3"))
            elif probe == _CLOCK:
                notify(self.link.rx, bytes.fromhex("6e09010078"))
            elif probe == _LIGHT:
                notify(self.link.rx, bytes.fromhex("6e0e00037f"))
            self.startup.pop(0)
            return

        if self.low is not None:
            if len(data) != 5 or data[1] != 6 or not _checked(data):
                raise ValueError("Luuna alarm requires the high frame immediately after low")
            minutes, mode = (data[2] << 8) | self.low, data[3]
            if minutes == mode == 0:
                self.alarm = None
            elif 1 <= minutes <= 1440 and (
                mode in (0x46, 0x45, 0x2E) or self.light and mode == 0x58
            ):
                self.alarm = minutes, mode
            else:
                raise ValueError("Invalid Luuna alarm time or preset")
            self.low = None
            notify(self.link.rx, bytes.fromhex("6e07010177" if self.alarm else "6e07010278"))
        elif data.startswith(_CALENDAR):
            self._sync(data)
        elif len(data) == 5 and data[1] == 5 and data[3] == 0 and _checked(data):
            self.low = data[2]
        elif self.light and len(data) == 10 and data[:3] == b"\x6e\x0c\xff":
            if data[5:7] != b"\x6e\x0d" or not _checked(data[:5]) or not _checked(data[5:]):
                raise ValueError("Invalid Luuna color pair")
        elif self.light and len(data) == 5 and data[1] == 11 and _checked(data):
            if data[2:4] == b"\x00\x00":
                raise ValueError("Luuna encodes an unlimited light duration as FFFF")
        elif compact and len(data) == 1:
            self._key(data[0])
        elif not compact and len(data) == 5 and data[1:3] == b"\x01\x00" and _checked(data):
            self._key(data[3])
        else:
            raise ValueError("Unexpected Luuna frame or checksum")

    def _sync(self, data: bytes) -> None:
        if len(data) != 13 or not data.startswith(_CALENDAR) or not _checked(data):
            raise ValueError("Invalid Luuna calendar")
        year, month, day, hour, minute, second = data[6:12]
        datetime(1970 + year, month, day, hour, minute, second)

    def _key(self, code: int) -> None:
        if self.held is not None and self.held != code:
            raise ValueError("Luuna motor changed during refresh")
        if code in self.motion:
            self.held = code
        elif code not in self.taps:
            raise ValueError(f"Key {code:02x} absent from the Luuna menu")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.light
            and self.lost_during_refresh
            and declared
            and (name, error, detail)
            == (
                "fault:link_loss",
                "ConnectionError",
                "Luuna operation lost its physical connection",
            )
        ):
            return "The link dropped between motor refreshes"
        if self.light or error != "ValueError":
            return None
        if (
            not declared
            and name in {"head_up", "head_down"}
            and detail == "Action unavailable for this Luuna product"
        ):
            return "Rise has a back and foot motor but no separate pillow motor"
        if declared and name == "alarm:tv" and detail == "Choose an alarm position this bed offers":
            return "TV is absent from the Rise alarm menu"
        if (
            declared
            and name == "light:warm"
            and detail
            == (
                "This light operation is not available on this bed. Use the color light operations "
                "if it has a color light"
            )
        ):
            return "Rise lacks the light menu even after the capability reply"
        return None


def _alarm(enabled: bool, **fields: object) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "weekdays": [],
                "reference_time": "local_start",
                "record_identity": None,
                **fields,
            }
        },
    )


def _light(operation: str, **fields: object) -> Description:
    return {"service": "luuna.request", "data": {"operation": operation, **fields}}


def build(route: Route) -> Recipe | None:
    if route.bed_type != "luuna" or route.variant not in {"rise", "riseprolight"}:
        return None
    link = endpoint(route)
    if not link or "write" not in route.layout["properties"][link.tx]:
        return None
    light = route.variant == "riseprolight"
    extra = {
        "alarm:tv": _alarm(True, hour=3, minute=4, wake_action="tv"),
        "light:warm": _light("light_warm", value=50),
    }
    if light:
        extra.update(
            {
                "light:timer": _light("light_seconds", value=300),
                "light:always": _light("light_seconds", value=0),
                "light:off": _light("light_off"),
                "fault:link_loss": method("move_back_up"),
                "light:cold": _light("light_cold", value=100),
            }
        )
    else:
        extra["alarm:zero_g"] = _alarm(True, hour=3, minute=5, wake_action="zero_g")
    extra["alarm:cancel"] = _alarm(False)
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        Luuna(link, light=light),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=150 if light else None,
    )
