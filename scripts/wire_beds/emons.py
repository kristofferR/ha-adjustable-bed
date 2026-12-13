"""Emons Motion Bed 1.0.4 (5), P1-M0/M1/M2.

MODEL, POSITION and TOUCH define the latched controls. B707, FRAME, ALARM
and SLEEP define the clock-first writes. FEEDBACK establishes write-only
GATT. Initial poses, travel speed and timer expiry effects are synthetic.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_SERVICE = "518effe5-7e41-9710-0214-00adf8a7e5e8"
_WRITER = "518effe9-7e41-9710-0214-00adf8a7e5e8"
_DAYS = (0x40, 0x20, 0x10, 0x08, 0x04, 0x02, 0x01)
_SAVE_TO_RECALL = {0xFF: 0x49, 0xAF: 0xCE, 0x42: 0x23, 0x2A: 0x75}
_INTENSITY = {0x1A: 1, 0x65: 2, 0xC1: 3}
_WAVE = {0x37: 1, 0x73: 2, 0x7C: 3}
_TIMER_MINUTES = {0x91: 10, 0x30: 20, 0x88: 30}


@dataclass(frozen=True)
class _Alarm:
    enabled: bool
    weekdays: tuple[int, ...]
    action_bit: int
    seconds: int


class Emons:
    def __init__(self, model: str) -> None:
        self.model = model
        self.axes = ("back", "legs") if model == "m2" else ("back", "legs", "head")
        third = self.axes[:2] if model == "m2" else ("head",)
        self._moves = {
            0xDB: (("back",), 1), 0x2C: (("back",), -1),
            0x54: (("legs",), 1), 0x44: (("legs",), -1),
            0x20: (third, 1), 0xAB: (third, -1),
        }
        self.pose = dict.fromkeys(self.axes, 0)
        self.presets = {code: self.pose.copy() for code in (0x53, *_SAVE_TO_RECALL.values())}
        self.active_preset: int | None = None
        self.motion: tuple[tuple[str, ...], int] | None = None
        self._last_ms = 0
        self.clock: tuple[int, int] | None = None
        self._clock_pending = False
        self.alarm: _Alarm | None = None
        self.sleep_until_ms: int | None = None
        self.massage_until_ms: int | None = None
        self.intensity = 0
        self.wave = 1

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        del notify  # The app never consumes bed payloads.
        self._advance(now_ms)
        if action == "before":
            return b""
        if action == "disconnect":
            self._clock_pending = False
            return b""
        if action != "write" or uuid != _WRITER:
            raise ValueError(f"unexpected Emons GATT operation {action} on {uuid}")
        if len(data) != 8 or data[:2] != b"\x1d\x5c" or sum(data) % 256 != 255:
            raise ValueError(f"invalid Emons frame: {data.hex()}")
        kind, days, flags, hi, lo = data[2:7]
        if kind == 0x55 and not (days or flags or hi):
            self._action(lo, now_ms)
        else:
            self._schedule(kind, days, flags, (hi << 8) | lo, now_ms)
        self._clock_pending = kind == 0xA7
        return b""

    def _advance(self, now_ms: int) -> None:
        if self.motion is not None:
            axes, direction = self.motion
            for axis in axes:
                self.pose[axis] = max(0, min(10_000, self.pose[axis] + direction * (now_ms - self._last_ms)))
        self._last_ms = now_ms
        if self.massage_until_ms is not None and now_ms >= self.massage_until_ms:
            self.massage_until_ms = None
            self.intensity = 0
        if self.sleep_until_ms is not None and now_ms >= self.sleep_until_ms:
            self.sleep_until_ms = None

    def _action(self, code: int, now_ms: int) -> None:
        if code in self._moves:
            if self.motion is not None:
                raise ValueError("Emons motion started before its preceding release")
            self.motion = self._moves[code]
            self.active_preset = None
        elif code == 0x0E:
            if self.motion is None:
                raise ValueError("Emons release without a preceding movement")
            self.motion = None
        elif code == 0x83:
            self.active_preset = None
        elif code in self.presets:
            self.active_preset = code
            self.pose = self.presets[code].copy()
        elif code in _SAVE_TO_RECALL:
            self.presets[_SAVE_TO_RECALL[code]] = self.pose.copy()
        elif self.model == "m0" and code in _INTENSITY:
            self.intensity = _INTENSITY[code]
        elif self.model == "m0" and code in _WAVE:
            self.wave = _WAVE[code]
        elif self.model == "m0" and code in _TIMER_MINUTES:
            self.massage_until_ms = now_ms + _TIMER_MINUTES[code] * 60_000
        elif self.model == "m0" and code == 0xCB:
            self.intensity = 0
            self.massage_until_ms = None
        else:
            raise ValueError(f"unsupported Emons {self.model} action: {code:02x}")

    def _schedule(self, kind: int, mask: int, flags: int, seconds: int, now_ms: int) -> None:
        if kind in (0x8B, 0xDF) and not self._clock_pending:
            raise ValueError("Emons scheduling requires a preceding clock write")
        if kind == 0xDF and mask == flags == 0 and seconds in (0, 600, 900, 1200, 1500, 1800, 2100):
            self.sleep_until_ms = now_ms + seconds * 1000 if seconds else None
            return
        pm = flags & 1
        if seconds <= 43_200 and (not pm or 0 < seconds < 43_200):
            local_seconds = seconds + pm * 43_200
            if kind == 0xA7 and mask in _DAYS and flags == pm:
                self.clock = _DAYS.index(mask), local_seconds
                return
            action = flags & 0xFE
            if kind == 0x8B and action.bit_count() == 1 and seconds % 60 == 0:
                days = tuple(day for day, bit in enumerate(_DAYS) if mask & bit)
                enabled = bool(mask & 0x80)
                if not enabled or days:
                    self.alarm = _Alarm(enabled, days, action, local_seconds)
                    return
        raise ValueError(f"invalid Emons scheduling fields for type {kind:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        if name in {"feet_up", "feet_down"} and not declared and (
            detail == "Contract Test Bed does not support independent foot movement."
        ):
            return "P1 has no independent foot control on any of the three models."
        if self.model == "m2" and name in {"head_up", "head_down"} and not declared and (
            detail == f"Contract Test Bed does not support {name}."
        ):
            return "P1-M2 uses the third movement for back and legs together."
        if self.model == "m0" and name == "massage_all_0" and declared and (
            detail == "Contract Test Bed does not support massage intensity."
        ):
            return "P1-M0 offers intensities 1–3 and a separate vibration-off command."
        return None


def build(route: Route) -> Recipe | None:
    model = route.variant
    if model not in ("m0", "m1", "m2") or _WRITER not in route.layout["services"].get(_SERVICE, ()):
        return None
    # The app writes its stored schedule at discovery on all models. HA's
    # startup writes nothing and exposes an explicit alarm action only on M0.
    alarms = {
        f"alarm:{label}": method("configure_alarm", {"alarm": {
            "enabled": label != "off",
            "weekdays": [1, 5, 6] if label != "off" else [],
            "hour": hour, "minute": minute, "wake_action": wake,
            "massage_intensity": intensity, "confirm_custom_position": wake != "massage",
            "reference_time": "local_start", "record_identity": None,
        }})
        for label, hour, minute, wake, intensity in (
            ("massage", 18, 37, "massage", 2),
            ("memory_a", 6, 23, "memory_1", 1),
            ("memory_b", 12, 0, "memory_2", 1),
            ("off", 0, 0, "massage", 1),
        )
    } if model == "m0" else {}
    return Recipe(Emons(model), extra=alarms, timed_lease=True, renew=(1250, 750))
