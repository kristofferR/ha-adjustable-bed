"""Tempur Curve 1.7 (16), com.ore.tempur, P1 repair 001 and audit 002.

E-GATT, E-KEYS, E-HOLD, E-NOTIFY and R033-001 supply the remote, timer
samples and two-table alarm rules. This capture opens the remote, so it
waits for the delayed local clock before probing controls. The app itself
admits commands once both handles are bound. There is no clock ACK,
position feedback or alarm readback. Services, properties (Android inherits
write type), link loss, timer progression and sample delivery are synthetic.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

_HELD = {1, 2, 4, 8, 0x2000, 0x4000, 0x8000, 0x08001000}
_PULSES = {0x200, 0x400, 0x800}
_TAPS = {0x1000, 0x20000, 0x08000000}
_DISMISS = bytes.fromhex("e180049a")
_TIMER = (
    bytes(14) + b"\xff\0",
    bytes(14) + b"\x01\0",
    bytes(15) + b"\x02" + bytes(3),
    bytes(14) + b"\x03" + bytes(5),
)


class TempurCurve:
    def __init__(self, roles: dict[str, str], status: str) -> None:
        self.roles = roles
        self.status = status
        self.subscribed_at: int | None = None
        self.clock: datetime | None = None
        self.active = 0
        self.dismiss_pending = False
        self.timer = 0
        self.full_tables: set[int] = set()

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if self.roles.get(uuid) != service:
            raise ValueError("Tempur Curve requires the last match for each characteristic")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed_at = self.clock = None
            self.active = 0
            self.dismiss_pending = False
        elif action == "subscribe" and uuid == FFE_STATUS and self.subscribed_at is None:
            self.subscribed_at = now_ms
            notify(self.status, _TIMER[self.timer])
        elif action == "before":
            if self.active or self.dismiss_pending or self.clock is None:
                raise ValueError("Tempur Curve missing release, second dismissal or startup clock")
        elif action == "write" and uuid == FFE_WRITE and self.subscribed_at is not None:
            if now_ms - self.subscribed_at < 2000:
                raise ValueError("Tempur Curve remote clock sent too early")
            self._write(data, notify)
        else:
            raise ValueError("Tempur Curve requires an FFE4 subscription before FFE9 writes")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if not checked(data):
            raise ValueError("Invalid Tempur Curve checksum")
        key = key_word("e5le", data)
        if self.active and key != 0 and (key != self.active or key in _PULSES):
            raise ValueError("Tempur Curve key changed or pulse repeated before release")
        if self.dismiss_pending and data != _DISMISS:
            raise ValueError("Tempur Curve requires a second dismissal")
        if len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
        elif self.clock is None:
            raise ValueError("Tempur Curve remote requires clock initialization")
        elif key == 0 or key in _HELD or key in _PULSES:
            self.active = key
            if key == 0x200:
                self.timer = (self.timer + 1) % len(_TIMER)
                # In 16 and 19 byte reports bit 5 precedes the timer byte.
                if self.timer == 1:
                    notify(self.status, bytes(13) + b"\x20\x03\0")
                if self.timer == 2:
                    notify(self.status, bytes(14) + b"\x20\x03" + bytes(3))
                notify(self.status, _TIMER[self.timer])
        elif data == _DISMISS:
            self.dismiss_pending = not self.dismiss_pending
        elif len(data) == 16 and data[:3] in (b"\xed\x80\x03", b"\xed\x80\x02"):
            self._alarm(data)
        elif key not in _TAPS and not (
            len(data) == 18 and data[:2] == b"\xef\x02" and data[2] and not data[16]
        ):
            raise ValueError("Unknown Tempur Curve P1 command")

    def _alarm(self, data: bytes) -> None:
        table = data[2]
        occupied = 0
        for offset in (3, 7, 11):
            row = data[offset : offset + 4]
            if not any(row):
                continue
            hour, minute, days, wake = row
            if table == 3:
                valid = hour < 24 and minute < 60 and days > 0x80
            else:
                # Same-day subtraction can produce signed components in the app.
                h, m, s = memoryview(row[:3]).cast("b")
                valid = (
                    abs(h) < 24
                    and abs(m) < 60
                    and abs(s) < 60
                    and not min(h, m, s) < 0 < max(h, m, s)
                )
            if not valid or wake not in (0, 3):
                raise ValueError("Invalid Tempur Curve alarm record")
            occupied += 1
        if occupied == 3:
            self.full_tables.add(table)
        else:
            self.full_tables.discard(table)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name in ("alarm:delay_overflow", "alarm:weekly_overflow")
            and self.full_tables == {2, 3}
            and error == "ValueError"
            and detail == "Each alarm table supports at most 3 enabled records"
        ):
            return "Moving a slot would overflow one full table. Both writes must be withheld."
        return None


def _alarm(slot: int, hour: int, minute: int, days: list[int], *, wake: bool) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": True,
                "slot": slot,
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
    services = route.layout.get("services", {})
    roles = {
        uuid: service
        for service, chars in services.items()
        for uuid in chars
        if uuid in (FFE_STATUS, FFE_WRITE)
    }
    if (
        route.bed_type != "tempur_curve"
        or route.variant not in (None, "auto")
        or route.entry_data.get("product_type", "standard") != "standard"
        or len(roles) != 2
    ):
        return None
    status = FFE_STATUS
    if (
        route.layout.get("service_scoped")
        and sum(FFE_STATUS in chars for chars in services.values()) > 1
    ):
        status = f"{roles[FFE_STATUS]}/{FFE_STATUS}"
    return Recipe(
        TempurCurve(roles, status),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "stop:after_recall": steps(method("preset_flat"), method("stop_all")),
            "timer:next": press("massage_timer"),
            "fault:link_loss": method("hold_control", "head_down", 1000),
            "after_reconnect:timer": press("massage_timer"),
            "rename:limit": method("rename_device", "ABCDEFGHIJKLMN"),
            "rename:accent": method("rename_device", " é "),
            "alarm:weekly": _alarm(1, 7, 30, [0], wake=False),
            "alarm:once": _alarm(1, 8, 15, [], wake=False),
            "alarm:later": _alarm(2, 9, 15, [], wake=False),
            "alarm:third_delay": _alarm(3, 10, 15, [], wake=False),
            "alarm:monday": _alarm(4, 7, 30, [0], wake=True),
            "alarm:monday_sunday": _alarm(4, 7, 30, [0, 6], wake=True),
            "alarm:quiet": _alarm(5, 8, 30, [0, 6], wake=False),
            "alarm:third_weekly": _alarm(6, 9, 30, [0, 6], wake=True),
            "alarm:delay_overflow": _alarm(4, 11, 15, [], wake=False),
            "alarm:weekly_overflow": _alarm(1, 10, 30, [0], wake=False),
        },
    )
