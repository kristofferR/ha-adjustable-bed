"""Ergomotion, com.sfd.ergomotion 1.6.4, repair 002 and GATT repair 002.

The corrected command table, V01-V47 and GATT_SELECTION describe the BLE
keys, releases, alarm tables, timer parser and independent last-match roles.
Services and properties, timer progression, when the parser samples arrive
and link loss are synthetic. The app inherits the write type and has no
position parser, alarm readback or command acknowledgments.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

# V13, V09, V11, V12. Only an F1 prefix puts a 19-byte timer in byte 14.
_TIMER = (
    bytes(14) + b"\xff" + bytes(5),
    bytes(14) + b"\x01\0",
    b"\xf1" + bytes(13) + b"\x02" + bytes(4),
    b"\x01" + bytes(14) + b"\x03" + bytes(3),
)


class ErgomotionApp:
    def __init__(self, layout: str, roles: dict[str, str]) -> None:
        self.roles = roles
        self.status = FFE_STATUS
        self.held = {1, 2, 4, 8, 0x08001000}
        self.taps = {0x200, 0x400, 0x800, 0x1000, 0x08000000}
        if layout == "B2":
            self.taps.update((0x80000, 0x100000, 0x200000))
        else:
            self.held.update((0x2000, 0x4000))
            self.taps.add(0x100)
        if layout in {"C1", "D1"}:
            self.taps.update((0x20000, 0x800000, 0x1000000))
        if layout == "D1":
            self.held.update((0x10, 0x20, 0x40, 0x80))
        self.subscribed = False
        self.active = 0
        self.pending_zeros = 0
        self.timer = 0
        self.clock: datetime | None = None
        self.tables: dict[int, bytes] = {}

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != self.roles.get(uuid):
            raise ValueError("Ergomotion requires the last matching characteristic for each role")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.active = self.pending_zeros = 0
        elif action == "subscribe" and uuid == FFE_STATUS and not self.subscribed:
            self.subscribed = True
            notify(self.status, bytes(13) + b"\x20\x01\0")  # V10, suppressed.
            notify(self.status, _TIMER[self.timer])
        elif action == "before":
            if self.active or self.pending_zeros:
                raise ValueError("Ergomotion command ended without its release sequence")
        elif action == "write" and uuid == FFE_WRITE and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError("Ergomotion requires an FFE4 subscription before FFE9 writes")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        key = key_word("e5le", data)
        if key == 0:
            # Delayed zeros on reset, lounge, TV, tilt and lumbar can
            # interleave with refreshes. A tap instead ends with three zeros.
            self.active = 0
            self.pending_zeros = max(0, self.pending_zeros - 1)
        elif self.pending_zeros or (self.active and self.active != key):
            raise ValueError("Ergomotion key changed before release")
        elif key in self.held:
            self.active = key
        elif key in self.taps:
            self.pending_zeros = 3
            if key == 0x200:
                self.timer = (self.timer + 1) % len(_TIMER)
                if self.timer == 1:
                    notify(self.status, bytes(17))  # V14, unsupported length.
                if self.timer == 2:
                    notify(self.status, bytes(14) + b"\x07" + bytes(5))  # V15, unknown.
                notify(self.status, _TIMER[self.timer])
        elif key is not None:
            raise ValueError("Unknown Ergomotion key for this layout")
        elif not checked(data):
            raise ValueError("Invalid Ergomotion checksum")
        elif len(data) == 10 and data.startswith(b"\xe7\x80\x01"):
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
        elif len(data) == 16 and data[:3] in (b"\xed\x80\x03", b"\xed\x80\x02"):
            self._alarm(data)
        elif not (len(data) == 18 and data.startswith(b"\xef\x02") and data[2]):
            raise ValueError("Unexpected Ergomotion frame")

    def _alarm(self, data: bytes) -> None:
        table = data[2]
        for offset in (3, 7, 11):
            row = data[offset : offset + 4]
            if not any(row):
                continue
            hour, minute, day_or_second, wake = row
            if table == 3:
                valid = hour < 24 and minute < 60 and 0 < day_or_second < 128
            else:
                # Relative time is the same-day difference, narrowed to bytes.
                h, m, s = memoryview(row[:3]).cast("b")
                valid = (
                    abs(h) < 24
                    and abs(m) < 60
                    and abs(s) < 60
                    and not min(h, m, s) < 0 < max(h, m, s)
                )
            if not valid or wake not in (0, 3):
                raise ValueError("Invalid Ergomotion alarm record")
        self.tables[table] = data[3:15]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name == "stop_wake_routine"
            and error == "ValueError"
            and detail == "This bed's alarm cannot be dismissed from Home Assistant"
        ):
            return "Ergomotion offers schedule writes but has no BLE alarm dismissal command."
        weekly = self.tables.get(3)
        if (
            weekly is not None
            and all(weekly[2::4])
            and declared
            and name == "alarm:overflow"
            and error == "ValueError"
            and detail == "Each alarm table supports at most 3 enabled records"
        ):
            return "V40 dispatches no frame when a fourth weekly record exceeds the three slots."
        return None


def _alarm(
    slot: int, hour: int, minute: int, days: list[int], *, wake: bool = False, enabled: bool = True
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
        route.bed_type != "ergomotion_app"
        or route.variant not in (None, "auto")
        or layout not in ("B1", "B2", "C1", "D1")
        or len(roles) != 2
    ):
        return None
    bed = ErgomotionApp(layout, roles)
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
            "rename:limit": method("rename_device", "ABCDEFGHIJKLMNO"),
            "alarm:weekly": _alarm(1, 6, 45, list(range(7)), wake=True),
            "alarm:once": _alarm(1, 7, 30, [], wake=True),
            "alarm:clear": _alarm(1, 0, 0, [], enabled=False),
            "alarm:sunday": _alarm(1, 6, 45, [6]),
            "alarm:monday": _alarm(2, 7, 15, [0]),
            "alarm:tuesday": _alarm(3, 8, 30, [1]),
            "alarm:overflow": _alarm(4, 9, 0, [2]),
            "timer:next": press("timer"),
            "fault:link_loss": method("hold_control", "foot_up", 1000),
            "after_reconnect:timer": press("timer"),
        },
    )
