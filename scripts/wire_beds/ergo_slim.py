"""Ergo Slim 1.3 (6), com.sfd.slim, remote screens A, B and C.

The partial report's four repairs (SFD-SLIM-001 to 004) and GATT_SELECTION
passed their scoped rechecks. Each role uses its last match. Android requests
local notifications at every read match. HA subscribes to the selected one.
This models a ready remote, without copying Android's stuck discovery latch
or stale handles. Services, properties (the app inherits write type), link
loss, timer progression and sample triggers are synthetic. The timer is the
only parsed feedback. No ACK, position or alarm readback is assumed.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

_DISMISS = bytes.fromhex("e180049a")
_TIMER = (
    bytes(14) + b"\xff\0",
    bytes(14) + b"\x01" + bytes(5),
    bytes(14) + b"\x02\0",
    b"\xf1" + bytes(13) + b"\x03" + bytes(4),
)


class ErgoSlim:
    def __init__(self, style: str, roles: dict[str, str], status: str) -> None:
        self.roles = roles
        self.status = status
        self.held = {1, 2, 4, 8, 0x2000, 0x4000}
        self.pulses = {0x08000000}
        self.taps = {0x1000, 0x20000}
        if style == "A":
            self.held.add(0x08001000)
            self.pulses.update((0x800000, 0x1000000))
            self.taps.add(0x2000000)
        else:
            self.held.add(0x8000)
            self.pulses.update((0x200, 0x400, 0x800))
            if style == "B":
                self.held.add(0x10000)
                self.pulses.add(0x100)
            else:
                self.held.update((0x10, 0x20))
        self.subscribed = False
        self.clock: datetime | None = None
        self.active = 0
        self.timer = 0
        self.dismissals = 0
        self.weekly_full = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if self.roles.get(uuid) != service:
            raise ValueError("Ergo Slim requires the last match for each role")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.clock = None
            self.active = self.dismissals = 0
        elif action == "subscribe" and uuid == FFE_STATUS and not self.subscribed:
            self.subscribed = True
            if self.timer == 2:
                # F4 reports the current 20-minute value at byte 15, not 14.
                notify(self.status, b"\xf4" + bytes(14) + b"\x02" + bytes(3))
            else:
                notify(self.status, bytes(17))
                notify(self.status, _TIMER[self.timer])
                notify(self.status, bytes(14) + b"\x04\0")
                notify(self.status, bytes(14) + b"\x01" + bytes(4))
        elif action == "before":
            if self.clock is None or self.active:
                raise ValueError("Ergo Slim missing startup clock or key release")
            if self.dismissals not in (0, 4):
                raise ValueError("Incomplete Ergo Slim alarm dismissal")
            self.dismissals = 0
        elif action == "write" and uuid == FFE_WRITE and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError("Ergo Slim requires an FFE4 subscription before FFE9 writes")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if not checked(data):
            raise ValueError("Invalid Ergo Slim checksum")
        key = key_word("e5le", data)
        if self.active and key != 0 and (key != self.active or key in self.pulses):
            raise ValueError("Ergo Slim key changed or pulse repeated before release")
        if self.dismissals and (data != _DISMISS or self.dismissals == 4):
            raise ValueError("Expected four consecutive Ergo Slim dismissal writes")
        if len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
        elif self.clock is None:
            raise ValueError("Ergo Slim remote requires clock initialization")
        elif key == 0 or key in self.held or key in self.pulses:
            self.active = key
            if key == 0x200:
                self.timer = (self.timer + 1) % len(_TIMER)
                if self.timer == 1:
                    notify(self.status, bytes(13) + b"\x20\x02\0")
                if self.timer == 2:
                    notify(self.status, bytes(7) + b"\x01" + bytes(6) + b"\x02\0")
                notify(self.status, _TIMER[self.timer])
        elif key is not None:
            if key not in self.taps:
                raise ValueError("Unknown key for this Ergo Slim layout")
        elif data == _DISMISS:
            self.dismissals += 1
        elif len(data) == 16 and data[:3] in (b"\xed\x80\x03", b"\xed\x80\x02"):
            self._alarm(data)
        elif not (len(data) == 18 and data[:2] == b"\xef\x02" and data[2] and not data[16]):
            raise ValueError("Unknown Ergo Slim command")

    def _alarm(self, data: bytes) -> None:
        weekly = data[2] == 3
        for offset in (3, 7, 11):
            row = data[offset : offset + 4]
            if not any(row):
                continue
            if weekly:
                valid = row[0] < 24 and row[1] < 60 and row[2] > 0x80
            else:
                # The negative 90-second vector narrows to 00 FF E2.
                h, m, s = memoryview(row[:3]).cast("b")
                valid = (
                    abs(h) < 24
                    and abs(m) < 60
                    and abs(s) < 60
                    and not min(h, m, s) < 0 < max(h, m, s)
                )
            if not valid or row[3] not in (0, 3):
                raise ValueError("Invalid Ergo Slim alarm record")
        if weekly:
            self.weekly_full = all(data[5:15:4])

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.weekly_full
            and name == "alarm:overflow"
            and error == "ValueError"
            and detail == "Each alarm table supports at most 3 enabled records"
        ):
            return "All three weekly slots are occupied. Even a quiet fourth alarm would overflow."
        return None


def _alarm(slot: int, hour: int, minute: int, days: list[int], *, wake: bool) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "slot": slot,
                "enabled": True,
                "hour": hour,
                "minute": minute,
                "weekdays": days,
                "massage": wake,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    style = route.entry_data.get("product_type", "A")
    services = route.layout.get("services", {})
    roles = {
        uuid: service
        for service, chars in services.items()
        for uuid in chars
        if uuid in (FFE_STATUS, FFE_WRITE)
    }
    if (
        route.bed_type != "ergo_slim"
        or route.variant not in (None, "auto")
        or style not in ("A", "B", "C")
        or len(roles) != 2
    ):
        return None
    status = FFE_STATUS
    if (
        route.layout.get("service_scoped")
        and sum(FFE_STATUS in chars for chars in services.values()) > 1
    ):
        status = f"{roles[FFE_STATUS]}/{FFE_STATUS}"
    extra: dict[str, Description] = {}
    if style != "A":
        extra["timer:next"] = press("massage_timer")
    extra["fault:link_loss"] = method("hold_control", "head_down", 1000)
    if style == "A":
        extra["after_reconnect:level"] = press("level")
    else:
        extra["after_reconnect:timer"] = press("massage_timer")
    return Recipe(
        ErgoSlim(style, roles, status),
        lease_control={"A": "head_up", "B": "music", "C": "m3_out"}[style],
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "stop:after_recall": steps(method("preset_flat"), method("stop_all")),
            **extra,
            "rename:limit": method("rename_device", "Bed-Name-00001"),
            "alarm:once": _alarm(1, 4, 23, [], wake=True),
            "alarm:weekly": _alarm(1, 7, 5, [0, 2, 6], wake=True),
            "alarm:quiet": _alarm(2, 8, 30, [6], wake=False),
            "alarm:third": _alarm(3, 9, 15, [0], wake=True),
            "alarm:overflow": _alarm(4, 10, 0, [0], wake=False),
        },
    )
