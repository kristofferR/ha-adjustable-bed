"""芝华仕 (CHEERS Bluetooth Bed Remote) 1.0 (1) A293, a write-only receiver.

The report fixes the service pair, the words, the 100 ms refresh, the three
release writes and the 50 ms massage spacing. The app writes no CCCD and drops
what FFE4 reports, so this receiver never answers. ATT modes, delivery timing
and link loss are synthetic. Requests are tracked without predicting travel or
what a stored-position reset does.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method, press, set_value, steps

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_SERVICE, _TX = "0000ffe5" + _BT, "0000ffe9" + _BT
_MOTIONS = {
    0x01: "back_up", 0x02: "back_down", 0x04: "foot_up", 0x08: "foot_down",
    0x10: "union_up", 0x20: "union_down", 0xFFFFFFFF: "reset",
}
_PRESETS = {0x01000001: "zero_g", 0x01000002: "flat", 0x01000008: "a", 0x01000009: "b"}
_SAVES = {0x20000008: "a", 0x20000009: "b"}
_LEVELS = {0x10000020: "wave", 0x10000010: "head", 0x11000010: "foot"}
_TIMERS = {0x10000030: 10, 0x10000031: 20, 0x10000032: 30}
_REFRESH_MS, _MASSAGE_MS = 100, 50


class CheersBed:
    # One stop, two refreshes, then the refresh that meets the dropped link.
    loss_deadline_ms = 207
    loss_write_count = 3

    def __init__(self) -> None:
        self.motion: str | None = None
        self.interrupted: str | None = None
        self.preset: str | None = None
        self.saved: set[str] = set()
        self.resets = 0
        self.light: bool | None = None
        self.levels: dict[str, int] = {}
        self.timer_minutes: int | None = None
        # Times of the stops that followed a movement; three finish its release.
        self.release: list[int] | None = None
        self._last: tuple[int, int | None] = (0, None)

    def respond_gatt(
        self, action: str, service_uuid: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service_uuid != _SERVICE:
            raise ValueError("CHEERS writes to FFE9 under FFE5")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion is not None or self.release is not None:
                raise ValueError("movement or its release left unfinished")
            self._last = (now_ms, None)
        elif action == "disconnect":
            self.interrupted, self.motion, self.release = self.motion, None, None
        elif action == "write":
            if uuid != _TX or len(data) != 8 or data[:3] != b"\xe5\xfe\x16":
                raise ValueError("expected an eight-byte E5 FE 16 frame on FFE9")
            if sum(data) % 256 != 255:
                raise ValueError("invalid CHEERS checksum")
            word = int.from_bytes(data[3:7], "big")
            self._apply(word, now_ms)
            self._last = (now_ms, word)
        else:
            raise ValueError(f"unexpected CHEERS operation {action} on {uuid}")
        return b""

    def _apply(self, word: int, now_ms: int) -> None:
        at, previous = self._last
        if word == 0:
            self._stop(now_ms)
        elif self.motion is not None:
            if _MOTIONS.get(word) != self.motion:
                raise ValueError("expected the held key or a stop")
            if previous == word and now_ms - at < _REFRESH_MS:
                raise ValueError("refresh arrived before 100 ms")
        elif self.release is not None:
            raise ValueError("release interrupted by another word")
        elif word in _MOTIONS:
            if previous != 0:
                raise ValueError("a hold starts with one stop")
            self.motion, self.preset = _MOTIONS[word], None
            self.resets += self.motion == "reset"
        elif word == 0x01000000:
            self.preset = None
        elif word in _PRESETS:
            self.preset = _PRESETS[word]
        elif word in _SAVES:
            self.saved.add(_SAVES[word])
        elif word in (0x31000000, 0x31000001):
            self.light = bool(word & 1)
        elif word in _TIMERS:
            self.timer_minutes = _TIMERS[word]
        elif (zone := _LEVELS.get(word & ~3)) is not None:
            # One gesture sends the timer, wave, head and foot in this order.
            before = _LEVELS.get((previous or 0) & ~3)
            follows = previous in _TIMERS or (before, zone) in (("wave", "head"), ("head", "foot"))
            if follows and now_ms - at < _MASSAGE_MS:
                raise ValueError("massage words arrived closer than 50 ms")
            self.levels[zone] = word & 3
        else:
            raise ValueError(f"unknown CHEERS order {word:08x}")

    def _stop(self, now_ms: int) -> None:
        if self.motion is not None:
            self.motion, self.release = None, [now_ms]
        elif self.release is not None:
            self.release.append(now_ms)
            if len(self.release) == 3:
                if now_ms - self.release[1] < _REFRESH_MS:
                    raise ValueError("the third stop follows 100 ms later")
                self.release = None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.interrupted == "union_up"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The synthetic link loss interrupts the combined hold before its next refresh."
        return None


def recipe(route: Route) -> Recipe | None:
    if route.layout["services"].get(_SERVICE, []).count(_TX) != 1:
        return None
    extra = {
        f"number:ore_comfort_massage_{zone}={level}": set_value(
            "number", f"ore_comfort_massage_{zone}", level
        )
        for zone in ("head", "foot", "wave")
        for level in (1, 2)
    }
    extra["massage:stop_then_start"] = steps(
        method("set_massage_timer", 20),
        method("set_massage_level", "wave", 3),
        method("set_massage_level", "head", 2),
        method("set_massage_level", "foot", 1),
        method("massage_off"),
        press("ore_comfort_massage_start"),
    )
    diagnostics = ("app_package",)
    observe = {"read_positions": diagnostics}
    loss = route.receiver_options.get("link_loss")
    if loss:
        extra["fault:link_loss"] = cover("both", "open")
        extra["after_reconnect:both_open"] = cover("both", "open")
        observe["after_reconnect:both_open"] = diagnostics
    return Recipe(
        CheersBed(),
        extra=extra,
        observe_after=observe,
        renew=(1200, 800),
        loss_after_ms=155 if loss else None,
    )
