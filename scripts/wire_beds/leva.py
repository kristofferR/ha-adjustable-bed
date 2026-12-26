"""com.levasleep.bedremote 1.0.3, corrected Remote/Home matrix and P1/P2/P3 vectors.

Nordic notifications only reach the app's logger. No reachable alarm, status or
motor-position exchange. The receiver enforces the app's gesture, repeated STOP
and clock ordering on the synthetic ATT timeline. Link loss is injected.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import FiniteProbe, Notify, Recipe, Route

_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"

# All masks below are little-endian. P3 flat is in the high byte.
_NORDIC_PRESETS = {8, 0x100000}
_OKIN_PRESETS = {0x08000000, 0x1000}


class Leva:
    loss_deadline_ms = 100  # First scheduled refresh after the injected loss.

    def __init__(self, model: str, receiver: str) -> None:
        self.receiver = receiver
        self.expanded = model != "elite250"
        self.four_axes = model in ("ascent", "evolutionlx", "questelite")
        if model == "elite500" and receiver != "nordic":
            self.remote = "P3"
        elif receiver == "okin":
            self.remote = None  # Home quick presets only.
        elif model in ("evolutionlx", "questelite"):
            self.remote = "P1"
        else:
            self.remote = "P2"

        self.quick = _OKIN_PRESETS | ({0x4000, 0x8000} if self.expanded else set())
        if self.remote == "P3":
            self.motion = {1, 2, 4, 8}
            self.taps = self.quick | {0x20000, 0x800, 0x400, 0x200, 0x400000}
        elif self.remote:
            p1 = self.remote == "P1"
            high = {1, 2, 4 if p1 else 7, 8}
            if self.four_axes:
                high.update((0x10 if p1 else 0x50, 0x20, 0x40, 0x80))
            self.motion = {value << 24 for value in high}
            self.taps = _NORDIC_PRESETS.copy()
            if self.expanded:
                self.taps.update((0x800000, 0x400000, 0x200, 0x40000, 0x80000))
                self.taps.update((0x100, 0x200000, 0x10000) if p1 else (0x20000, 0x10))
        else:
            self.motion = set()
            self.taps = set()
        self.subscribed = self.lost_hold = False
        self.held = b""
        self.releases = 0
        self.clocks = 0
        self.ready_ms: int | None = None

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != (_FFE5 if uuid == _FFE9 else _UART):
            raise ValueError("wrong Leva service for characteristic")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held or self.releases:
                raise ValueError("Leva incomplete release before next command")
            if self.clocks:
                raise ValueError("Leva incomplete clock triplet")
        elif action == "disconnect":
            self.lost_hold = self.held.hex() in (
                "040200000001",
                "05020000000100",
                "e5fe160100000005",
            )
            self.held = b""
            self.releases = self.clocks = 0
            self.subscribed = False
            self.ready_ms = None
        elif action == "subscribe" and uuid == _RX and self.receiver == "nordic":
            self.subscribed = True
        elif action != "write" or (self.receiver == "nordic" and not self.subscribed):
            raise ValueError("unexpected Leva operation or missing Nordic subscription")
        elif self.releases:
            if data != self.held or uuid != (_FFE9 if data.startswith(b"\xe5") else _TX):
                raise ValueError("Leva interrupted STOP copies")
            self.releases -= 1
            if not self.releases:
                self.held = b""
        elif uuid == _TX and self.remote == "P2" and data.startswith(b"\x07\x04"):
            self._clock(data, now_ms)
        else:
            route, key = self._decode(uuid, data)
            if key == 0:
                if self.held and route != self.remote:
                    raise ValueError("wrong Leva release route")
                if route == "P2":
                    self.clocks = 0
                    self.ready_ms = None
                    self.held = b""
                else:
                    self.held = data
                    self.releases = 2
            elif self.held and data != self.held:
                raise ValueError("Leva changed key before release")
            elif route == "P2" and (self.ready_ms is None or now_ms < self.ready_ms):
                raise ValueError("Leva Ascent missing clock or settle delay")
            elif route == self.remote and key in self.motion:
                self.held = data
            elif key not in (self.taps if route == self.remote else self.quick):
                raise ValueError("unsupported Leva model or Home preset")
        return b""

    def _decode(self, uuid: str, data: bytes) -> tuple[str, int]:
        if (
            uuid == _FFE9
            and self.receiver in ("okin", "dual")
            and len(data) == 8
            and data.startswith(b"\xe5\xfe\x16")
        ):
            if sum(data) & 255 != 255:
                raise ValueError("bad Leva OKIN complement")
            return "P3", int.from_bytes(data[3:7], "little")
        if uuid == _TX:
            if self.remote == "P1" and len(data) == 6 and data.startswith(b"\x04\x02"):
                return "P1", int.from_bytes(data[2:], "little")
            if (
                self.remote == "P2"
                and len(data) == 7
                and data.startswith(b"\x05\x02")
                and data[-1] == 0
            ):
                return "P2", int.from_bytes(data[2:6], "little")
        raise ValueError("wrong Leva endpoint or frame format")

    def _clock(self, data: bytes, now_ms: int) -> None:
        if self.held or len(data) != 9:
            raise ValueError("unexpected Leva clock")
        year, month, day, weekday, hour, minute, second = (
            int(f"{value:02x}") for value in data[2:]
        )
        if datetime(2000 + year, month, day, hour, minute, second).isoweekday() % 7 != weekday:
            raise ValueError("wrong Leva clock weekday")
        self.clocks = (self.clocks + 1) % 3
        self.ready_ms = None if self.clocks else now_ms + 500

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if self.lost_hold and (name, error, detail) == (
                "fault:link_loss",
                "BedNotConnectedError",
                "The bed is not connected. Check that it is powered on and in range, then try again.",
            ):
                return "The link drops after the first head-up write and before its refresh."
            return None
        if self.remote != "P1" and (name, error, detail) == (
            "memory_recall_1",
            "ValueError",
            "This memory slot is unavailable",
        ):
            return "Only the Evolution Remote exposes memory recalls."
        unsupported = {"memory_program_1": "save memory preset"}
        if self.remote == "P1":
            unsupported["memory_program_2"] = "save memory preset"
        if self.remote != "P2":
            unsupported["sync_clock"] = "set bed clock"
        if not self.expanded:
            unsupported.update(preset_anti_snore="anti-snore", preset_tv="TV")
        if not self.expanded or not self.remote:
            unsupported["lights_toggle"] = "light"
        if not self.expanded or self.remote not in ("P2", "P3"):
            unsupported["massage_mode_step"] = "cycle massage mode"
        for direction in ("up", "down"):
            if not self.four_axes or not self.remote:
                for axis in ("lumbar", "pillow"):
                    unsupported[f"{axis}_{direction}"] = f"{axis}_{direction}"
            if not self.remote:
                for axis, key in (
                    ("head", "back"),
                    ("back", "back"),
                    ("feet", "legs"),
                    ("legs", "legs"),
                ):
                    unsupported[f"{axis}_{direction}"] = f"{key}_{direction}"
        if (feature := unsupported.get(name)) and (error, detail) == (
            "ServiceValidationError",
            f"Contract Test Bed does not support {feature}.",
        ):
            if feature == "save memory preset":
                return "Leva exposes memory recall only, with no programming action."
            if not self.remote:
                return "Only the Home quick presets have a route on this receiver."
            if name == "sync_clock":
                return "Only the Ascent route sends a clock."
            if self.remote == "P1":
                return "Evolution has massage intensity and timer keys only."
            return "This Leva model omits the control from its Remote."
        return None


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("product_type")
    if (
        route.bed_type != "leva"
        or route.variant not in ("nordic", "dual", "okin")
        or model not in ("ascent", "elite250", "elite500", "evolutionlx", "questelite")
    ):
        return None
    bed = Leva(model, route.variant)
    if not bed.remote:
        # Home-only taps drain the single in-flight write. They have no release.
        return Recipe(bed, finite=FiniteProbe(method("preset_flat"), 5, 3, cancel_only=True))
    extra: dict[str, Description] = {}
    drop = route.receiver_options.get("drop_hold", False)
    if drop:
        if bed.remote == "P2":
            extra["before_loss:clock"] = method("sync_clock")
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:back"] = method("move_back_down")
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.variant == "dual" and bed.remote != "P3":
        extra["stop_after_home_flat"] = steps(press("leva_home_flat"), method("stop_all"))
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=50 if drop else None)
