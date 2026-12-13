"""Intellibed Sleep Genius 2.1.67, com.mobile.intellibed.

OLD and HHC follow the reached E04–E09 paths and the Identify follow-up.
OLD reports use the E09 structural vector and its documented field values.
Initial state, state transition details and notification timing are synthetic.
HHC has no usable app readback: it subscribes FFE1 but the UI filters FFE4.
The 100 ms movement cadence is sourced. Its modeled idle timeout does not
establish hardware stopping behavior.

The Identify follow-up proves one head-up write per setup click. HA has no
matching setup action. Anti-snore reachability is unresolved. The app's
conditional light-on prelude and potentially compounding timer differ from
HA's unconditional light-on prelude and nominal countdown. Capture exercises
HA's acknowledged writes while the app's runtime write type is unverified.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from scripts import wire_calls

from . import Notify, Recipe, Route

type Variant = Literal["old", "hhc"]

_FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_UNAVAILABLE = "The bed no longer offers this option. Reload the bed, then try again."
_INTERRUPTED = frozenset({"stop:back_open", "stop:back_close", "stop:legs_open", "stop:legs_close"})

# OLD commands are single bits in a little-endian payload. HHC is command then parameter.
_OLD_MOVES = {1: "head up", 2: "head down", 4: "feet up", 8: "feet down"}
_HHC_MOVES = {2: "head up", 1: "head down", 8: "feet up", 4: "feet down"}
_OLD_PRESETS = {0x08000000: "flat", 0x1000: "tv", 0x4000: "zero gravity", 0x2000: "lounge"}
_HHC_PRESETS = {0x5555: "flat", 0x800A: "tv", 0x800B: "zero gravity", 0x800C: "lounge"}
_OLD_STEPS = {0x800: (0, 1), 0x800000: (0, -1), 0x400: (1, 1), 0x1000000: (1, -1)}
_HHC_STEPS = {0x8102: (0, 1), 0x8104: (0, -1), 0x8103: (1, 1), 0x8105: (1, -1)}
_HHC_LEVELS = {0: 0, 40: 1, 80: 2, 120: 3}
_HHC_TIMERS = {0x827B: 1, 0x827C: 2, 0x827D: 3}
_COLORS = {(2, 82, 119), (0, 64, 0), (2, 120, 50), (80, 2, 119)}
_LEVEL_CODES = (0, 1, 3, 6)
_TIMER_CODES = (255, 1, 2, 3)


@dataclass
class Intellibed:
    variant: Variant
    massage: list[int] = field(default_factory=lambda: [1, 3])
    timer: int = 2
    light_on: bool = True
    color: tuple[int, ...] = ()
    preset: str | None = None
    _motion: tuple[str, int] | None = None
    _last_refresh: int | None = None
    _last_report: bytes | None = None
    _rgb: list[int] = field(default_factory=list)
    _last_component: int = 0

    def active_movement(self, now_ms: int) -> str | None:
        """Represent refresh silence with a synthetic two-interval threshold."""
        if self._motion is not None and now_ms - self._motion[1] < 200:
            return self._motion[0]
        return None

    def _report(self, notify: Notify) -> None:
        data = bytearray(15)
        data[7], data[8] = (_LEVEL_CODES[level] for level in self.massage)
        data[13], data[14] = int(self.light_on), _TIMER_CODES[self.timer]
        frame = bytes(data)
        if frame != self._last_report:
            notify(_FFE4, frame)
            self._last_report = frame

    def _refresh(self, movement: str, now_ms: int) -> None:
        if self._last_refresh is not None and now_ms - self._last_refresh != 100:
            raise ValueError("Intellibed motion refresh must be 100 ms apart")
        self._last_refresh = now_ms
        self._motion = movement, now_ms
        self.preset = None

    def _step(self, step: tuple[int, int]) -> None:
        zone, delta = step
        self.massage[zone] = min(3, max(0, self.massage[zone] + delta))

    def _massage_off(self) -> None:
        self.massage[:] = [0, 0]
        self.timer = 0

    def _old(self, frame: bytes, now_ms: int) -> None:
        if len(frame) != 8 or frame[:3] != b"\xe5\xfe\x16" or sum(frame) & 0xFF != 0xFF:
            raise ValueError("invalid Intellibed OLD frame")
        command = int.from_bytes(frame[3:7], "little")
        if command in _OLD_MOVES:
            self._refresh(_OLD_MOVES[command], now_ms)
        elif command in _OLD_PRESETS:
            self.preset = _OLD_PRESETS[command]
        elif command in _OLD_STEPS:
            self._step(_OLD_STEPS[command])
        elif command == 0x02000000:
            self._massage_off()
        elif command == 0x200:
            self.timer = (self.timer + 1) % len(_TIMER_CODES)
        elif command == 0x20000:
            self.light_on = not self.light_on
        else:
            raise ValueError("unknown Intellibed OLD command")

    def _color_component(self, index: int, value: int, now_ms: int) -> None:
        if (
            not self.light_on
            or index != len(self._rgb)
            or (index > 0 and now_ms - self._last_component != 100)
        ):
            raise ValueError("invalid Intellibed HHC color sequence")
        self._rgb.append(value)
        self._last_component = now_ms
        if index == 2:
            color = tuple(self._rgb)
            if color not in _COLORS:
                raise ValueError("unknown Intellibed HHC color")
            self.color = color
            self._rgb.clear()

    def _hhc(self, frame: bytes, now_ms: int) -> None:
        if frame == b"\x00\x02\x00\x00":  # E06 raw timer step.
            self.timer = (self.timer + 1) % len(_TIMER_CODES)
            return
        if (
            len(frame) != 9
            or frame[:2] != b"\x24\x23"
            or frame[-2:] != b"\x41\x0d"
            or frame[2] ^ frame[3] ^ frame[4] ^ frame[5] != frame[6]
        ):
            raise ValueError("invalid Intellibed HHC frame")
        command = int.from_bytes(frame[2:4], "big")
        value = int.from_bytes(frame[4:6], "big")
        if command in (0x8279, 0x827A) and value in _HHC_LEVELS:
            self.massage[command - 0x8279] = _HHC_LEVELS[value]
        elif 0x80E8 <= command <= 0x80EA and value <= 255:
            self._color_component(command - 0x80E8, value, now_ms)
        elif value:
            raise ValueError("unexpected Intellibed HHC parameter")
        elif command in _HHC_MOVES:
            self._refresh(_HHC_MOVES[command], now_ms)
        elif command in _HHC_PRESETS:
            self.preset = _HHC_PRESETS[command]
        elif command in _HHC_STEPS:
            self._step(_HHC_STEPS[command])
        elif command in _HHC_TIMERS:
            self.timer = _HHC_TIMERS[command]
        elif command == 0x8100:
            self._massage_off()
        elif command in (0x80F1, 0x80F2):
            self.light_on = command == 0x80F1
            self.color = ()
            self._rgb.clear()
        else:
            raise ValueError("unknown Intellibed HHC command")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        match action, uuid:
            case "before", "-":
                self._last_refresh = None
                if self.variant == "old":
                    # Poll the synthetic receiver state between commands. There is
                    # no source evidence of command acknowledgements on FFE4.
                    self._report(notify)
            case "disconnect", "-":
                self._motion = None
                self._last_refresh = None
                self._last_report = None
                self._rgb.clear()
            case "subscribe", _ if uuid == (_FFE4 if self.variant == "old" else _FFE1):
                if self.variant == "old":
                    self._last_report = None
                    self._report(notify)
            case "write", _ if uuid == (_FFE9 if self.variant == "old" else _FFE1):
                if self.variant == "old":
                    self._old(data, now_ms)
                else:
                    self._hhc(data, now_ms)
            case _:
                raise ValueError("unexpected Intellibed GATT operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (error, detail) != ("ServiceValidationError", _UNAVAILABLE):
            return None
        if not declared and name == "stop_all":
            return "Neither route has a global movement STOP frame."
        if declared and name in _INTERRUPTED:
            return "Historical probe calls global STOP after cancelling refresh. Motor STOP ends refresh alone."
        if self.variant == "old" and not declared and name in {"lights_on", "lights_off"}:
            return "OLD has one light-toggle command and cannot set light power directly."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if (
        route.variant == "old"
        and _FFE9 in services.get(_FFE5, ())
        and _FFE4 in services.get(_FFE0, ())
        and "write" in props.get(_FFE9, ())
        and "notify" in props.get(_FFE4, ())
    ):
        return Recipe(
            Intellibed("old"),
            timed_lease=True,
            renew=(1200, 800),
            observe_after_notify=("raw_status", "raw_fields", "report_revision"),
            extra={"session:unsubscribe": wire_calls.method("stop_notify")},
            observe_after={"session:unsubscribe": ("raw_status", "raw_fields")},
        )
    if (
        route.variant == "hhc"
        and _FFE1 in services.get(_FFE0, ())
        and {"write", "notify"} <= set(props.get(_FFE1, ()))
    ):
        extra = {
            f"massage:{zone}_level_{level}": wire_calls.set_value(
                "number",
                f"intellibed_hhc_massage_{zone}_intensity",
                level,
            )
            for zone in ("head", "foot")
            for level in (1, 2)
        }
        extra["massage:expire"] = wire_calls.method("set_massage_timer", 10)
        extra["session:unsubscribe"] = {
            **wire_calls.method("stop_notify"),
            "before": {"wait_ms": 600_250},
        }
        return Recipe(Intellibed("hhc"), timed_lease=True, renew=(1200, 800), extra=extra)
    return None
