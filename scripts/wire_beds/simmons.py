"""SIMMONS (com.okin.simmons 1.12.9, build 99), accepted report 004.

E-GATT, E-WRITE, E-UI, E-STOP and E-CLOCK define the transport and writes.
E-ALARM, E-CLOSE and E-PARSER-SLOTS (including IA-001/002) define the
alarm records and readback. Layout combinations, initial alarm values,
reserved notification bytes, link loss and immediate delivery are synthetic. The app
does not decode motor position or receive acknowledgments for controls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import Description, method, steps, stop

_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
_FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"

_P1_CONTROL = b"\xe6\xfe\x16"
_P2_CONTROL = b"\x05\x02"
_P1_CLOCK = b"\xe7\x80\x01"
_P2_CLOCK = b"\x07\x04"
_P1_ALARM = b"\xed\x80\x03"
_COMMON_MASKS = frozenset({1, 2, 4, 8, 0x08000000, 0x10000, 0x20000})
_REGULAR_MASKS = frozenset({0x1000, 0x4000, 0x8000})
_INCLINED_MASKS = frozenset({0x10, 0x1000, 0x20})
_REGULAR_PRESETS = {
    "preset_zero_g": "zero gravity",
    "preset_tv": "TV/PC",
    "preset_anti_snore": "anti-snore",
}
_PEER_CONFLICT = (
    "Please do not set the same alarm timing for [Set 1] and [Set 2]: the other "
    "enabled alarm already uses this time or mode."
)
_CUSTOM_WARNING = (
    "Custom Mode alarms move the bed to the saved Custom Mode angles. Check the "
    "back/foot angles first: extreme custom angles can cause injury. Set "
    "confirm_custom_mode to proceed."
)


@dataclass(frozen=True)
class _Alarm:
    hour: int
    minute: int
    week: int
    mode: int

    def fields(self) -> bytes:
        return bytes((self.hour, self.minute, self.week, self.mode))

    def smartbed_report(self, slot: int) -> bytes:
        fields = (self.week, self.mode, self.hour, self.minute)
        return bytes((0xA5, 0x0C + slot, 0x0E, 0, *fields, 0, 1))


@dataclass
class _Receiver:
    loss_deadline_ms = 700  # Next refresh at 300 ms, release attempts at 400 and 700 ms.

    okin: bool
    inclined: bool
    writer: tuple[str, str]
    reader: tuple[str, str]
    notify_target: str
    alarms: list[_Alarm]
    subscribed: bool = False
    clock: bytes | None = None
    pressed: int | None = None
    interrupted: int | None = None
    reported_peer: bool = False
    released_ms: int | None = None
    refreshed_ms: int | None = None
    masks: frozenset[int] = field(init=False)
    modes: frozenset[int] = field(init=False)

    def __post_init__(self) -> None:
        self.masks = _COMMON_MASKS | (_INCLINED_MASKS if self.inclined else _REGULAR_MASKS)
        custom, flat, anti_snore = (17, 28, 16) if self.okin else (5, 9, 4)
        self.modes = frozenset((custom, flat) if self.inclined else (custom, flat, anti_snore))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect" and uuid == "-":
            self.interrupted = self.pressed
            self.pressed = self.refreshed_ms = self.released_ms = None
            self.subscribed = False
            self.clock = None
            return b""
        if action == "before" and uuid == "-":
            if self.pressed is not None or self.released_ms is not None:
                raise ValueError("SIMMONS control crossed a command boundary without both STOPs")
            return b""
        raise ValueError(f"SIMMONS {action} requires the service for {uuid}")

    def respond_gatt(
        self,
        action: str,
        service_uuid: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        channel = (service_uuid, uuid)
        if action == "subscribe" and channel == self.reader:
            self.subscribed = True
        elif action == "write" and channel == self.writer and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected SIMMONS {action} on {service_uuid}/{uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data.startswith((_P1_CONTROL, _P2_CONTROL)):
            self._control(data, now_ms)
        elif self.pressed is not None or self.released_ms is not None:
            raise ValueError("SIMMONS configuration before completing release")
        elif self.okin and data == b"\xe1\x80\x03\x9b":
            self._observe_peer()
            notify(
                self.notify_target, _P1_ALARM + b"".join(record.fields() for record in self.alarms)
            )
        elif not self.okin and data in (b"\x00\xc0", b"\x00\xd0"):
            slot = int(data[1] == 0xD0)
            if slot == 0:
                self._observe_peer()
            notify(self.notify_target, self.alarms[slot].smartbed_report(slot))
        elif data.startswith(_P1_CLOCK if self.okin else _P2_CLOCK):
            self._set_clock(data)
        elif self.okin and data.startswith(_P1_ALARM):
            if len(data) != 16 or data[11:15] != bytes(4) or sum(data) % 256 != 255:
                raise ValueError("invalid SIMMONS OKIN alarm table")
            self._store_alarms([_Alarm(*data[3:7]), _Alarm(*data[7:11])])
        elif not self.okin and data[:2] in (b"\x07\x05", b"\x07\x06"):
            if len(data) != 9 or data[6:] not in (bytes(3), b"\x00\x01\x01"):
                raise ValueError("invalid SIMMONS SmartBed alarm fields")
            week, mode, hour, minute = data[2:6]
            if (data[6:] == bytes(3) and any(data[2:6])) or bool(week) != bool(data[8]):
                raise ValueError("invalid SIMMONS SmartBed enabled flag")
            records = self.alarms.copy()
            records[data[1] - 5] = _Alarm(hour, minute, week, mode)
            self._store_alarms(records)
        else:
            raise ValueError(f"unknown SIMMONS write {data.hex()}")

    def _observe_peer(self) -> None:
        # Rejection classification runs after the plan, when this slot is off.
        first = self.alarms[0]
        if first.week and (first.hour, first.minute, first.mode) == (3, 0, 28 if self.okin else 9):
            self.reported_peer = True

    def _set_clock(self, data: bytes) -> None:
        if self.okin:
            if len(data) != 10 or sum(data) % 256 != 255:
                raise ValueError("invalid SIMMONS OKIN clock")
            # The low byte of the year since 1900, and months from zero.
            _, month, day, hour, minute, second = data[3:9]
            month += 1
        else:
            if len(data) != 9:
                raise ValueError("invalid SIMMONS SmartBed clock")
            year, month, day, weekday, hour, minute, second = data[2:]
            if datetime(2000 + year, month, day).isoweekday() != weekday:
                raise ValueError("invalid SIMMONS SmartBed weekday")
        if not 1 <= month <= 12 or not 1 <= day <= 31 or hour > 23 or minute > 59 or second > 59:
            raise ValueError("invalid SIMMONS clock fields")
        self.clock = data

    def _store_alarms(self, records: list[_Alarm]) -> None:
        if self.clock is None:
            raise ValueError("SIMMONS alarm programmed before setting the clock")
        first, second = records
        if first != self.alarms[0] and second != self.alarms[1]:
            raise ValueError("SIMMONS alarm update changed the peer")
        if (
            first.week
            and second.week
            and (
                first.mode == second.mode
                or (first.hour, first.minute) == (second.hour, second.minute)
            )
        ):
            raise ValueError("conflicting SIMMONS alarm records")
        for record, previous in zip(records, self.alarms, strict=True):
            if (
                self.okin
                and record != previous
                and not record.week
                and record != _Alarm(previous.hour, previous.minute, 0, 0)
            ):
                raise ValueError("SIMMONS OKIN disable must keep the time and clear the type")
            if record.hour > 23 or record.minute > 59:
                raise ValueError("invalid SIMMONS alarm time")
            if record.week and record.mode not in self.modes:
                raise ValueError("unavailable SIMMONS alarm mode")
            # A one-off encodes one day. A repeating alarm needs at least one day.
            if record.week == 0x80 or (record.week < 0x80 and record.week.bit_count() > 1):
                raise ValueError("invalid SIMMONS alarm weekday")
        self.alarms = records

    def _control(self, data: bytes, now_ms: int) -> None:
        p1 = data.startswith(_P1_CONTROL)
        if p1 and len(data) == 9 and data[7] == 0 and sum(data) % 256 == 255:
            word = int.from_bytes(data[3:7], "little")
        elif not p1 and len(data) == 7 and data[6] == 0:
            word = int.from_bytes(data[2:6], "big")
        else:
            raise ValueError("invalid SIMMONS control frame")
        # Inclined builders always use the raw frame, even on OKIN.
        if p1 != (self.okin and not (self.inclined and word in _INCLINED_MASKS)):
            raise ValueError("wrong SIMMONS control framing for this layout")
        if word == 0:
            if self.released_ms is None:
                if self.refreshed_ms is not None and now_ms - self.refreshed_ms < 100:
                    raise ValueError("SIMMONS first STOP before the 100 ms release delay")
                self.released_ms = now_ms
            elif now_ms - self.released_ms == 300:
                self.pressed = self.refreshed_ms = self.released_ms = None
            else:
                raise ValueError("SIMMONS second STOP did not follow at 300 ms")
        else:
            if word not in self.masks:
                raise ValueError(f"unavailable SIMMONS control {word:#x}")
            if self.released_ms is not None or self.pressed not in (None, word):
                raise ValueError("SIMMONS control replaced an incomplete release")
            if self.refreshed_ms is not None and now_ms - self.refreshed_ms < 300:
                raise ValueError("SIMMONS control refreshed before 300 ms")
            self.pressed, self.refreshed_ms = word, now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.inclined
            and not declared
            and name in _REGULAR_PRESETS
            and error == "ValueError"
            and detail == "This bed model does not offer that control"
        ):
            return f"The inclined page has no {_REGULAR_PRESETS[name]} preset (E-LAYOUT)."
        if (
            declared
            and self.okin
            and self.writer == (_FFE5, _FFE9)
            and self.interrupted == 1
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "Synthetic link loss during the first head-up interval prevents refresh and release."
        if not declared or error != "ValueError":
            return None
        if self.reported_peer and detail == _PEER_CONFLICT:
            if name == "alarm:reject_peer_time":
                return "The enabled peer already uses 03:00 (E-ALARM-UI)."
            if name == "alarm:reject_peer_mode":
                return "The enabled peer already uses Flat Position (E-ALARM-UI)."
        if (
            self.inclined
            and name == "alarm:anti_snore"
            and detail == "Alarm mode must be custom_mode or flat"
        ):
            return "The inclined alarm page offers only Custom Mode and Flat Position (E-ALARM-UI)."
        if (
            name == "alarm:reject_unconfirmed"
            and self.reader == (_FFE0, _FFE4)
            and detail == _CUSTOM_WARNING
        ):
            return "The app requires confirmation before enabling a Custom Mode alarm (E-ALARM-UI)."
        return None


def _alarm(
    slot: int,
    mode: Literal["off", "flat", "custom_position", "anti_snore"],
    hour: int = 0,
    minute: int = 0,
    *,
    weekdays: tuple[int, ...] = (),
    confirm: bool = False,
) -> Description:
    fields: dict[str, object] = {
        "reference_time": "local_start",
        "record_identity": None,
        "weekdays": list(weekdays),
        "enabled": mode != "off",
        "slot": slot,
    }
    if mode != "off":
        fields.update(hour=hour, minute=minute, wake_action=mode)
    if mode == "custom_position":
        fields["confirm_custom_position"] = confirm
    request = {"alarm": fields}
    return steps(method("check_alarm", request), method("configure_alarm", request))


def _monday_custom(slot: int, *, confirm: bool = True) -> Description:
    return _alarm(slot, "custom_position", 7, 30, weekdays=(0,), confirm=confirm)


def build(route: Route) -> Recipe | None:
    variant = route.variant or "auto"
    if route.bed_type != "simmons" or variant not in {
        "auto",
        "simmons_okin",
        "simmons_smartbed",
        "simmons_inclined",
        "simmons_inclined_okin",
        "simmons_inclined_smartbed",
    }:
        return None
    inclined = variant.startswith("simmons_inclined")
    name = route.entry_data.get("ble_device_name")
    okin = variant.endswith("_okin") or (
        variant in ("auto", "simmons_inclined")
        and isinstance(name, str)
        and name.lower().startswith("okin")
    )
    writers = {(_UART, _TX), (_FFE5, _FFE9)}
    readers = {(_UART, _RX), (_FFE0, _FFE4)}
    layout = [
        (service, char) for service, chars in route.layout["services"].items() for char in chars
    ]
    writer = next((role for role in reversed(layout) if role in writers), None)
    reader = next((role for role in reversed(layout) if role in readers), None)
    if writer is None or reader is None:
        return None
    repeated_reader = sum(char == reader[1] for _, char in layout) > 1
    notify_target = (
        "/".join(reader) if route.layout.get("service_scoped") and repeated_reader else reader[1]
    )
    seed = [_Alarm(0, 0, 0, 0), _Alarm(8, 45, 0x84, 17 if okin else 5)]
    extra = {
        "alarm:enable_once": _alarm(1, "flat", 3, 0),
        "alarm:enable_weekly": _alarm(2, "custom_position", 9, 31, weekdays=(0, 6), confirm=True),
        "alarm:reject_peer_time": _alarm(2, "custom_position", 3, 0, confirm=True),
        "alarm:reject_peer_mode": _alarm(2, "flat", 9, 31),
        "alarm:disable_slot1": _alarm(1, "off"),
        "alarm:disable_slot2": _alarm(2, "off"),
    }
    # Reproduce T35–T41 on the two FFE4 layouts. The OKIN receiver keeps
    # its programmed table across a lost connection.
    fault = okin and writer == (_FFE5, _FFE9) and reader == (_FFE0, _FFE4)
    if reader == (_FFE0, _FFE4):
        if okin:
            extra["alarm:flat_peer"] = _alarm(2, "flat", 8, 45, weekdays=(1,))
        extra["alarm:reject_unconfirmed"] = _monday_custom(1, confirm=False)
        extra["alarm:custom_one"] = _monday_custom(1)
        if fault:
            extra["fault:link_loss"] = method("move_head_up")
            extra["after_reconnect:head_up"] = method("move_head_up")
        extra["alarm:clear_custom"] = _alarm(1, "off")
        if okin:
            extra["alarm:restore_custom"] = _monday_custom(1)
            extra["alarm:clear_flat"] = _alarm(2, "off")
        else:
            extra["alarm:custom_two"] = _monday_custom(2)
            extra["alarm:clear_custom_two"] = _alarm(2, "off")
    extra["alarm:anti_snore"] = _alarm(2, "anti_snore", 6, 15, weekdays=(2,))
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.sid == "simmons:ffe":
        extra["stop_during_save"] = stop(method("hold_control", "memory", 5500), scheduled=True, after_s=1)
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        _Receiver(okin, inclined, writer, reader, notify_target, seed),
        lease_control="head_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=150 if fault else None,
    )
