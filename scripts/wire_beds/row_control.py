"""ROW Control 2.0 (com.sfd.row), P1 repair 001 and GATT repair 001.

The repaired SOURCE_PROOF sections D-G and vectors V01-V36 cover remote
layouts, clock, alarm tables and the timer parser. GATT_SELECTION establishes
independent last-match roles and the two-second startup delay. Parent service
UUIDs, characteristic properties (the app leaves write type unchanged), timer
progression, sample triggers, initial state and link loss are synthetic.
There is no position parser, alarm readback or command acknowledgement.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
_STATUS = "0000ffe4-0000-1000-8000-00805f9b34fb"
# V20-V26. The two flagged samples have their respective length's bit 5 set.
_TIMER = (
    bytes(14) + b"\xff" + bytes(5),
    bytes(14) + b"\x03\x00",
    bytes(15) + b"\x02" + bytes(3),
)
_IGNORED = (
    bytes(14) + b"\x20" + bytes(5),
    bytes(13) + b"\x20\x01\x00",
    bytes(14) + b"\x20\x02" + bytes(3),
)


class RowControl:
    def __init__(self, writer: str, *, zero_g_box: bool) -> None:
        self.writer = writer
        self.held = {1, 2, 4, 8, 0x4000, 0x8000}
        self.taps = {0x1000, 0x08000000}
        self.pulses = {0x200}
        if zero_g_box:
            self.held.update((0x10000, 0x50, 0xA0))
            self.taps.add(0x20000)
        else:
            self.held.update((0x2000, 0x08001000))
            self.pulses.update((0x400, 0x800))
        self._connected_at: int | None = None
        self.clock: datetime | None = None
        self._active = 0
        self._timer = 0
        self.tables: dict[int, bytes] = {}
        self._saw_full_weekly = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if uuid == _WRITE and service != self.writer:
            raise ValueError("ROW Control requires the last matching writer")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._connected_at = self.clock = None
            self._active = 0
        elif action == "subscribe" and uuid == _STATUS and self._connected_at is None:
            self._connected_at = now_ms
            notify(_STATUS, bytes(18))
            notify(_STATUS, _TIMER[self._timer])
        elif action == "before":
            if self.clock is None or self._active:
                raise ValueError("ROW Control missing initialization or key release")
        elif action == "write" and uuid == _WRITE and self._connected_at is not None:
            if now_ms - self._connected_at < 2000:
                raise ValueError("ROW Control clock initialization is too early")
            self._write(data, notify)
        else:
            raise ValueError("ROW Control requires FFE4 subscription and FFE9 writes")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if sum(data) & 255 != 255:
            raise ValueError("invalid ROW Control checksum")
        if len(data) == 10 and data[:3] == b"\xe7\x80\x01" and not self._active:
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
            return
        if self.clock is None:
            raise ValueError("ROW Control requires clock initialization")
        if len(data) == 8 and data[:3] == b"\xe5\xfe\x16":
            key = int.from_bytes(data[3:7], "little")
            if self._active and key and (key != self._active or key in self.pulses):
                raise ValueError("ROW Control key changed or pulse repeated before release")
            if key == 0 or key in self.held or key in self.pulses:
                self._active = key
            elif key not in self.taps:
                raise ValueError("unexpected key for this ROW Control layout")
            if key == 0x200:
                self._timer = (self._timer + 1) % len(_TIMER)
                notify(_STATUS, _IGNORED[self._timer])
                notify(_STATUS, _TIMER[self._timer])
        elif self._active:
            raise ValueError("ROW Control command before release")
        elif len(data) == 16 and data[:3] in (b"\xed\x80\x03", b"\xed\x80\x02"):
            self._alarm(data)
        elif data == b"\xe1\x80\x04\x9a":
            return
        elif not (len(data) == 18 and data[:2] == b"\xef\x02" and data[2]):
            raise ValueError("unexpected ROW Control frame")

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
                # Same-day subtraction can also produce negative, narrowed bytes.
                h, m, s = memoryview(row[:3]).cast("b")
                valid = (
                    abs(h) < 24
                    and abs(m) < 60
                    and abs(s) < 60
                    and not min(h, m, s) < 0 < max(h, m, s)
                )
            if not valid or wake not in (0, 3):
                raise ValueError("invalid ROW Control alarm record")
        self.tables[table] = data[3:15]
        # Rejections are classified after the plan, once records have been removed.
        if table == 3 and all(any(data[i : i + 4]) for i in (3, 7, 11)):
            self._saw_full_weekly = True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "alarm:overflow"
            and error == "ValueError"
            and detail == "Each alarm table supports at most 3 enabled records"
            and self._saw_full_weekly
        ):
            return "All three repeating slots are occupied. A fourth record would exceed the table."
        return None


def _alarm(
    slot: int,
    hour: int,
    minute: int,
    days: tuple[int, ...],
    *,
    wake: bool = True,
    enabled: bool = True,
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "slot": slot,
                "hour": hour,
                "minute": minute,
                "weekdays": list(days),
                "massage": wake,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    product = route.entry_data.get("product_type", "Elevate")
    roles = {
        uuid: service
        for service, chars in route.layout.get("services", {}).items()
        for uuid in chars
    }
    if (
        route.bed_type != "row_control"
        or route.variant not in (None, "auto")
        or product not in ("Elevate", "Zero-G Box")
        or not {_WRITE, _STATUS} <= roles.keys()
    ):
        return None
    return Recipe(
        RowControl(roles[_WRITE], zero_g_box=product == "Zero-G Box"),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "stop:after_recall": steps(method("preset_flat"), method("stop_all")),
            "rename:accent": method("rename_device", "é"),
            "rename:limit": method("rename_device", "ABCDEFGHIJKLMNO"),
            "alarm:weekly": _alarm(1, 7, 30, (0, 2, 4)),
            "alarm:duplicate": _alarm(2, 7, 30, (0, 2, 4)),
            "alarm:third": _alarm(3, 8, 0, (6,)),
            "alarm:overflow": _alarm(4, 9, 0, (0,)),
            "alarm:remove_second": _alarm(2, 0, 0, (), enabled=False),
            "alarm:remove_third": _alarm(3, 0, 0, (), enabled=False),
            "alarm:once": _alarm(1, 7, 30, ()),
            "alarm:clear_once": _alarm(1, 0, 0, (), enabled=False),
            "alarm:no_vibration": _alarm(1, 6, 45, (0,), wake=False),
            "timer:next": press("timer"),
            "fault:link_loss": method("hold_control", "foot_up", 1000),
            "after_reconnect:timer": press("timer"),
        },
    )
