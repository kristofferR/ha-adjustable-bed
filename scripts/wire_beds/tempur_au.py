"""TEMPUR AU, com.sfd.tempur_au 1.6 (15), repair 002 and audit 003.

The BLE table, repaired F-01/F-03/F-05 and test-vectors.json supply the
keys, schedules, GATT roles and timer samples. Services, properties, link
loss, the timer cycle and delivery of samples on subscription or a timer
press are synthetic. Android write type is inherited. No motor position,
alarm readback, command receipt or physical wake effect is assumed.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

# Each accepted timer sample has an ignored counterpart in the report.
_SAMPLES = (
    (bytes(15), bytes(14) + b"\xff" + bytes(5)),
    (bytes(20), bytes(14) + b"\x01\0"),
    (bytes(13) + b"\x20\x02\0", bytes(14) + b"\x02\0"),
    (bytes(14) + b"\x20\x03" + bytes(3), bytes(15) + b"\x03" + bytes(3)),
)
_DISMISS = bytes.fromhex("e180049a")


class TempurAU:
    def __init__(self, layout: str, roles: dict[str, str]) -> None:
        self.roles = roles
        self.status = FFE_STATUS
        self.held = {1, 2, 4, 8, 0x08001000}
        self.pulses = {0x200, 0x400, 0x800}
        self.taps = {0x1000, 0x08000000}
        if layout != "B2":
            self.held.update((0x2000, 0x4000))
        else:
            self.taps.update((0x80000, 0x100000, 0x200000))
        if layout in ("B1", "C1", "D1"):
            self.taps.add(0x100)
        if layout in ("C1", "D1"):
            self.pulses.update((0x800000, 0x1000000))
        if layout in ("C1", "D1", "E1"):
            self.taps.add(0x20000)
        if layout in ("D1", "E1"):
            self.held.update((0x40, 0x80))
        if layout == "D1":
            self.held.update((0x10, 0x20))
        if layout == "E1":
            self.taps.update((0x8000, 0x10000))
        self.subscribed_at: int | None = None
        self.clock: datetime | None = None
        self.active = 0
        self.timer = 0
        self.dismiss_pending = False
        self.tables: dict[int, bytes] = {}

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != self.roles.get(uuid):
            raise ValueError("TEMPUR AU requires the last matching characteristic for each role")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed_at = self.clock = None
            self.active = 0
            self.dismiss_pending = False
        elif action == "subscribe" and uuid == FFE_STATUS and self.subscribed_at is None:
            self.subscribed_at = now_ms
            self._report(notify)
        elif action == "before":
            if self.clock is None or self.active or self.dismiss_pending:
                raise ValueError("TEMPUR AU missing clock, key release or second dismissal")
        elif action == "write" and uuid == FFE_WRITE and self.subscribed_at is not None:
            if now_ms - self.subscribed_at < 2000:
                raise ValueError("TEMPUR AU startup clock sent too early")
            self._write(data, notify)
        else:
            raise ValueError("TEMPUR AU requires an FFE4 subscription before FFE9 writes")
        return b""

    def _report(self, notify: Notify) -> None:
        for frame in _SAMPLES[self.timer]:
            notify(self.status, frame)

    def _write(self, data: bytes, notify: Notify) -> None:
        if not checked(data):
            raise ValueError("Invalid TEMPUR AU checksum")
        if self.dismiss_pending and data != _DISMISS:
            raise ValueError("TEMPUR AU expected a second dismissal")
        key = key_word("e5le", data)
        if self.active and key not in (0, self.active):
            raise ValueError("TEMPUR AU key changed before release")
        if len(data) == 10 and data.startswith(b"\xe7\x80\x01"):
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
        elif self.clock is None:
            raise ValueError("TEMPUR AU requires clock initialization on each connection")
        elif key == 0 or key in self.held:
            self.active = key
        elif key in self.pulses:
            if self.active:
                raise ValueError("TEMPUR AU pulse repeated before release")
            self.active = key
            if key == 0x200:
                self.timer = (self.timer + 1) % len(_SAMPLES)
                self._report(notify)
        elif key is not None:
            if key not in self.taps:
                raise ValueError("Unknown TEMPUR AU key for this layout")
        elif data == _DISMISS:
            self.dismiss_pending = not self.dismiss_pending
        elif len(data) == 16 and data[:3] in (b"\xed\x80\x03", b"\xed\x80\x02"):
            self._alarm(data)
        elif not (len(data) == 18 and data.startswith(b"\xef\x02") and data[2] and not data[16]):
            raise ValueError("Unexpected TEMPUR AU frame")

    def _alarm(self, data: bytes) -> None:
        table = data[2]
        for offset in (3, 7, 11):
            row = data[offset : offset + 4]
            if not any(row):
                continue
            hour, minute, day_or_second, wake = row
            if table == 3:
                valid = hour < 24 and minute < 60 and day_or_second > 0x80
            else:
                # F-01 includes a negative same-day difference (00 FF FF).
                h, m, s = memoryview(row[:3]).cast("b")
                valid = (
                    abs(h) < 24
                    and abs(m) < 60
                    and abs(s) < 60
                    and not min(h, m, s) < 0 < max(h, m, s)
                )
            if not valid or wake not in (0, 3):
                raise ValueError("Invalid TEMPUR AU alarm record")
        self.tables[table] = data[3:15]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        weekly = self.tables.get(3)
        if (
            weekly is not None
            and all(weekly[2::4])
            and declared
            and name == "alarm:overflow"
            and error == "ValueError"
            and detail == "Each alarm table supports at most 3 enabled records"
        ):
            return "All three weekly records are occupied. A fourth would overrun the table."
        return None


def _alarm(
    slot: int, hour: int, minute: int, days: list[int], *, wake: bool = True, enabled: bool = True
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "slot": slot,
                "enabled": enabled,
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
    layout = route.entry_data.get("product_type", "B2")
    services = route.layout.get("services", {})
    roles = {
        uuid: service
        for service, chars in services.items()
        for uuid in chars
        if uuid in (FFE_WRITE, FFE_STATUS)
    }
    if (
        route.bed_type != "tempur_au"
        or route.variant not in (None, "auto")
        or layout not in ("B1", "B2", "C1", "D1", "E1")
        or len(roles) != 2
    ):
        return None
    daily = list(range(7))
    bed = TempurAU(layout, roles)
    if (
        route.layout.get("service_scoped")
        and sum(FFE_STATUS in chars for chars in services.values()) > 1
    ):
        bed.status = f"{roles[FFE_STATUS]}/{FFE_STATUS}"
    return Recipe(
        bed,
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "stop:after_recall": steps(method("preset_flat"), method("stop_all")),
            "rename:trimmed": method("rename_device", "  Bed  "),
            "rename:limit": method("rename_device", "12345678901234"),
            "alarm:weekly": _alarm(1, 7, 30, daily),
            "alarm:once": _alarm(1, 7, 30, []),
            "alarm:clear": _alarm(1, 0, 0, [], enabled=False),
            "alarm:monday": _alarm(1, 6, 5, [0], wake=False),
            "alarm:early": _alarm(1, 6, 0, daily),
            "alarm:quiet": _alarm(2, 7, 15, daily, wake=False),
            "alarm:third": _alarm(3, 8, 30, daily),
            "alarm:overflow": _alarm(4, 9, 0, daily),
            "timer:next": press("timer"),
            "fault:link_loss": method("hold_control", "head_down", 1000),
            "after_reconnect:timer": press("timer"),
        },
    )
