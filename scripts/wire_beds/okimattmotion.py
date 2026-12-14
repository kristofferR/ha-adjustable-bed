"""OkimattMotion 1.1.1 (3), frozen app report row 137, protocol P1.

E01 defines the selector, E04-E06 the GATT roles and frame format, and
E07-E12 the command table and control lifecycles. FFE4 registration has
no live inbound parser (E13), so no reads, reports or acknowledgements are
generated. State tracks decoded commands only. There is no simulated travel,
alarm firing or firmware timeout, and ATT properties and effects on real
hardware are unverified. The transport interruption is synthetic.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time

from ..wire_calls import method
from . import Notify, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
_SERVICE = "0000ffe5" + _SIG
_WRITE = "0000ffe9" + _SIG
_NOTIFY = "0000ffe4" + _SIG
_DIRECTIONS = {1: "back_up", 2: "back_down", 4: "legs_up", 8: "legs_down"}
_COMBINED = {5: "both_up", 10: "both_down"}
_PRESETS = {1: "zero_g", 2: "flat", 3: "quiet_sleep", 4: "memory_a", 6: "memory_b"}
_TIMERS = {0x30: 10, 0x31: 20, 0x32: 30}


@dataclass(frozen=True)
class Alarm:
    clock: time
    target: time | None
    sleep_minutes: int | None
    wake_mode: bool


class OkimattMotion:
    loss_deadline_ms = 7  # Synthetic ATT completion boundary.

    def __init__(self, *, combined: bool) -> None:
        self.directions = _DIRECTIONS | _COMBINED if combined else _DIRECTIONS
        self.motion: str | None = None
        self.preset: str | None = None
        self.programmed: set[str] = set()
        self.intensity = 0
        self.wave = 0
        self.massage_minutes: int | None = None
        self.light: bool | None = None
        self.alarm: Alarm | None = None

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "before":
            if self.motion is not None:
                raise ValueError("OkimattMotion movement crossed a command boundary without STOP")
            return b""
        if action == "disconnect":
            # The active gesture is local to the session. Firmware behavior
            # after link loss is unknown.
            self.motion = None
            return b""
        if action in {"subscribe", "unsubscribe"} and uuid == _NOTIFY:
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError(f"unexpected OkimattMotion operation {action} on {uuid}")
        if not data or sum(data) % 256 != 255:
            raise ValueError(f"bad OkimattMotion checksum: {data.hex()}")
        if len(data) == 8 and data[:3] == b"\xe5\xfe\x16" and data[4:6] == b"\0\0":
            self._control(data[3], data[6])
        elif len(data) == 13 and data[:3] == b"\xea\xfe\x16" and data[8:10] == b"\x11\x22":
            self._schedule(data)
        else:
            raise ValueError(f"invalid OkimattMotion frame: {data.hex()}")
        return b""

    def _control(self, group: int, value: int) -> None:
        if group == 0 and value == 0:
            self.motion = None
        elif group == 0 and value in self.directions:
            self.motion = self.directions[value]
        elif group == 0x21 and value == 0:
            self.preset = None
        elif group == 0x21 and value in _PRESETS:
            self.preset = _PRESETS[value]
        elif group == 0x21 and value - 0x10 in _PRESETS:
            self.programmed.add(_PRESETS[value - 0x10])
        elif group == 0x10 and 0x10 <= value <= 0x13:
            self.intensity = value - 0x10
        elif group == 0x10 and 0x20 <= value <= 0x23:
            self.wave = value - 0x20
        elif group == 0x10 and value in _TIMERS:
            self.massage_minutes = _TIMERS[value]
        elif group == 0x30 and value in {0, 1}:
            self.light = bool(value)
        else:
            raise ValueError(f"unavailable OkimattMotion command {group:02x}/{value:02x}")

    def _schedule(self, data: bytes) -> None:
        second, minute, hour, target_minute, target_hour = data[3:8]
        sleep, wake = data[10:12]
        clock = time(hour, minute, second)
        if (target_minute, target_hour) == (0xFF, 0xFF):
            if (sleep, wake) != (0xFF, 0xFF):
                raise ValueError("OkimattMotion alarm cancel has active options")
            self.alarm = Alarm(clock, None, None, False)
            return
        if (sleep != 0xFF and sleep not in _TIMERS) or wake not in {4, 0xFF}:
            raise ValueError("invalid OkimattMotion alarm options")
        self.alarm = Alarm(clock, time(target_hour, target_minute), _TIMERS.get(sleep), wake == 4)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The synthetic link drops before the first ATT write reaches the receiver."
        return None


def build(route: Route) -> Recipe | None:
    if (
        route.bed_type != "okimattmotion"
        or route.variant not in (None, "auto")
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
    ):
        return None
    # The app's default 40 is an alias of selector 30. Both use the P1 GATT layout.
    return Recipe(
        OkimattMotion(combined=route.entry_data.get("product_type") != "20"),
        renew=(1250, 750),
        extra={
            "fault:link_loss": method("move_back_up"),
            "after_reconnect:back_up": method("move_back_up"),
        },
        loss_after_ms=3,
    )
