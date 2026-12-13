"""Rize Aviada 2.5 (6), com.ark.customatic.rize.leg, A175 P1/RIZE_LEG.

E03–E09 and E15 establish the UART destination, session frames, one-shot
lift, 200 ms massage refresh and separate release scopes. The signed app
has no readback, clock or alarm path. Its effective ATT write mode is unknown.
Session admission, initial state and relative command effects below are
synthetic. They track requests without assuming travel or light color.
The Android lift tap sends only LiftRelease. Home Assistant's cover tap
sends a start and a release 200 ms apart.
"""

from dataclasses import dataclass, field
from typing import ClassVar

from scripts import wire_calls

from . import Notify, Recipe, Route

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITER = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_OPEN = b"\x5a\x0b\x00\xa5"
_CLOSE = b"\x5a\x0d\x00\xa5"
_RECALLS = {0x10: "flat", 0x13: "zero gravity", 0x16: "anti-snore", 0x17: "lounge", 0x18: "incline"}
_SAVES = {0x23: "zero gravity", 0x27: "lounge", 0x28: "incline"}
_LIFT = ("head up", "head down", "foot up", "foot down", "leg up", "leg down")
_LOSS_MS = 175


@dataclass
class Aviada:
    """Validate the selected UART writer and track the reached commands."""

    loss_deadline_ms: ClassVar[int] = _LOSS_MS
    opened: bool = False
    lift: str | None = None
    recalled: str | None = None
    saved: set[str] = field(default_factory=set)
    massage: tuple[int, int] = (0, 0)
    wave: int | None = None
    light_steps: int = 0
    adjustment: tuple[int, int] | None = None
    repeating: bool = False

    def _end_command(self) -> None:
        if self.lift is not None:
            raise ValueError("lift still active without LiftRelease")
        if self.repeating:
            raise ValueError("massage adjustment still active without Release")
        # The same opcode can be a one-shot click, preceded by Release.
        self.adjustment = None

    def _alternate(self, key: int, now_ms: int) -> None:
        if key < len(_LIFT):
            if self.lift is not None:
                raise ValueError("lift started twice without LiftRelease")
            self.lift = _LIFT[key]
            return
        if not 0x60 <= key <= 0x63:
            raise ValueError(f"unknown Aviada alternate command {key:02x}")
        if key in (0x60, 0x61):
            if self.adjustment is not None:
                previous, at_ms = self.adjustment
                if previous != key or now_ms - at_ms != 200:
                    raise ValueError("massage hold changed key or 200 ms refresh cadence")
                self.repeating = True
            self.adjustment = (key, now_ms)
        delta = 1 if key in (0x60, 0x62) else -1
        head, foot = self.massage
        self.massage = (head + delta, foot + delta)

    def _normal(self, key: int) -> None:
        match key:
            case 0x0F:
                self.lift = None
            case 0x37:
                self.saved.clear()
            case 0x52 | 0x53 | 0x54:
                self.wave = key - 0x51
            case 0x60:
                self.massage = (self.massage[0] + 1, self.massage[1])
            case 0x62:
                self.massage = (self.massage[0], self.massage[1] + 1)
            case 0x6C:
                self.adjustment = None
                self.repeating = False
            case 0x6F:
                self.massage = (0, 0)
                self.wave = None
            case 0x70:
                self.light_steps += 1
            case 0x74:
                self.light_steps = 0
            case _ if key in _RECALLS:
                self.recalled = _RECALLS[key]
            case _ if key in _SAVES:
                self.saved.add(_SAVES[key])
            case _:
                raise ValueError(f"unknown Aviada normal command {key:02x}")

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if service != SERVICE:
            raise ValueError("Aviada writes require the Nordic UART service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._end_command()
        elif action == "disconnect":
            # Drop session bookkeeping. The APK gives no physical stopping guarantee.
            self.opened = self.repeating = False
            self.lift = self.adjustment = None
        elif action != "write" or uuid != WRITER:
            raise ValueError("unexpected Aviada GATT operation")
        elif data == _OPEN and not self.opened:
            self.opened = True
        elif not self.opened:
            raise ValueError("Aviada control requires SessionOpen")
        elif data == _CLOSE:
            self._end_command()
            self.opened = False
        elif len(data) != 7 or data[:4] != b"\x5a\x01\x03\x10" or data[-1] != 0xA5:
            raise ValueError("invalid Aviada frame")
        elif data[4] == 0x40:
            self._alternate(data[5], now_ms)
        elif data[4] == 0x30:
            self._normal(data[5])
        else:
            raise ValueError("unknown Aviada command group")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and name == "fault:link_loss" and (error, detail) == (
            "BedNotConnectedError",
            "The bed is not connected. Check that it is powered on and in range, then try again.",
        ):
            return "The receiver disconnected before the release. LiftRelease requires the original live session."
        if error != "ServiceValidationError":
            return None
        if (
            not declared
            and name in {"lumbar_up", "lumbar_down"}
            and detail == "Choose a head, foot or massage intensity hold."
        ):
            return "RIZE_LEG has three lift axes. The separate 40 06/07 lumbar commands have no live app caller."
        if declared and name == "refuse:hold_past_ceiling" and detail == (
            "Choose a hold duration from 1 to 10000 milliseconds."
        ):
            return "Home Assistant caps a single latched hold at 10 seconds."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "rize_aviada" or route.variant not in (None, "auto"):
        return None
    return Recipe(
        Aviada(),
        lease_control="head_down",
        renew=(1200, 800),
        loss_after_ms=_LOSS_MS,
        extra={
            "timed:leg_ceiling": wire_calls.timed_move("legs", True, 10_000),
            "refuse:hold_past_ceiling": wire_calls.method("hold_control", "legs_up", 10_001),
            "stop:massage_hold": wire_calls.stop(
                wire_calls.method("hold_control", "massage_up_held", 1000), scheduled=True, after_s=0.45,
            ),
            "fault:link_loss": wire_calls.method("hold_control", "legs_down", _LOSS_MS),
            "after_reconnect:stop": wire_calls.method("stop_all"),
        },
    )
