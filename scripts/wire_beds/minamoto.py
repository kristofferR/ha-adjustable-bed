"""Minamoto Bed 1.1.4 (40), com.okin.minamotobed.release, December 1 report E06–E16.

The December 3 addendum and audit correct the inclined reply marker to 0e. Inclined slot 2 is
07 06: the app stores 0xC, a doubled 6, at 0x2bd020 and 0x33a6cc.
The bed guide covers Home Assistant's regular table edits and saved schedules.
Scanner names, initial slots, query-time readback, persistence across the link
fault and delivery timing are synthetic. There is no position report.
"""

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps, stop

from . import Notify, Recipe, Route

_BASE = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_FFE_WRITE, _FFE_NOTIFY = "0000ffe9" + _BASE, "0000ffe4" + _BASE
_UART_WRITE, _UART_NOTIFY = "6e400002" + _NUS, "6e400003" + _NUS

# M01–M10, including the different M2 masks. Save repeats the recall key.
_KEYS = {
    "p1": {
        "e6fe16010000000004",
        "e6fe16020000000003",
        "e6fe16040000000001",
        "e6fe160800000000fd",
        "e6fe160000000800fd",
        "e6fe160010000000f5",
        "e6fe16008000000085",
        "e6fe160040000000c5",
        "e6fe16000001000004",
        "e6fe16000004000001",
    },
    "p2": {
        "05020000000100",
        "05020000000200",
        "05020000000400",
        "05020000000800",
        "05020800000000",
        "05020000100000",
        "05020000800000",
        "05020000400000",
        "05020001000000",
        "05020000200000",
    },
}
_STOP = {"p1": "e6fe16000000000005", "p2": "05020000000000"}
_TABLE = b"\xed\x80\x03"
_QUERY = {b"\x00\xc0": 1, b"\x00\xd0": 2}
_SLOT = {b"\x07\x05": 1, b"\x07\x06": 2}


class _Receiver:
    loss_write_count = 2
    loss_deadline_ms = 1000  # Next refresh at 600 ms, plus the two release deadlines.

    def __init__(self, route: str, writer: str, status: str) -> None:
        self.route, self.writer, self.status = route, writer, status
        self.subscribed = False
        self.held: bytes | None = None
        self.second_stop_due: int | None = None
        self.lost_hold = False
        # V40's inactive neighbor keeps its time and mode, but its sent week becomes zero.
        self.slots = {1: bytes(4), 2: bytes.fromhex("16 05 80 13") if route == "p1" else bytes(4)}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None or self.second_stop_due is not None:
                raise ValueError("Minamoto key crossed a command boundary without both STOPs")
        elif action == "disconnect":
            self.lost_hold = self.held is not None
            self.subscribed = False
            self.held = self.second_stop_due = None
        elif action == "subscribe" and uuid == self.status:
            self.subscribed = True
        elif action == "write" and uuid == self.writer and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected Minamoto {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data.hex() == _STOP[self.route]:
            self.held = None
            if self.second_stop_due is None:
                self.second_stop_due = now_ms + 300
            elif now_ms == self.second_stop_due:
                self.second_stop_due = None
            else:
                raise ValueError("Minamoto release attempts must be 300 ms apart")
        elif self.second_stop_due is not None or (self.held is not None and self.held != data):
            raise ValueError("Minamoto key changed before release")
        elif data.hex() in _KEYS[self.route]:
            self.held = data
        elif self.route == "p1":
            self._regular(data, notify)
        else:
            self._inclined(data, notify)

    def _regular(self, data: bytes, notify: Notify) -> None:
        if sum(data) & 255 != 255:
            raise ValueError("Bad Minamoto checksum")
        if data == b"\xe1\x80\x03\x9b":
            notify(self.status, _TABLE + self.slots[1] + self.slots[2])
        elif len(data) == 10 and data.startswith(b"\xe7\x80\x01"):
            year, month, day, hour, minute, second = data[3:9]
            datetime(1900 + year, 1 + month, day, hour, minute, second)
        elif len(data) == 16 and data.startswith(_TABLE) and data[11:15] == bytes(4):
            records = {1: data[3:7], 2: data[7:11]}
            for hour, minute, week, mode in records.values():
                if hour >= 24 or minute >= 60 or (week and (week == 128 or mode not in (17, 19))):
                    raise ValueError("Bad Minamoto regular alarm")
            self.slots = records
        else:
            raise ValueError(f"Unexpected Minamoto P1 frame {data.hex()}")

    def _inclined(self, data: bytes, notify: Notify) -> None:
        if slot := _QUERY.get(data):
            hour, minute, week, mode = self.slots[slot]
            # Opaque bytes and length follow the audited alarm-vector examples.
            notify(
                self.status,
                bytes((0xA5, 11 + slot, 14, 255, week, mode, hour, minute, 255, bool(week))),
            )
        elif len(data) == 9 and data[:2] == b"\x07\x04":
            year, month, day, weekday, hour, minute, second = data[2:]
            if datetime(2000 + year, month, day, hour, minute, second).isoweekday() != weekday:
                raise ValueError("Bad Minamoto clock weekday")
        elif len(data) == 9 and (slot := _SLOT.get(data[:2])):
            week, mode, hour, minute = data[2:6]
            if data[2:] != bytes(7) and (
                data[6:] != b"\x00\x01\x01"
                or not week & 127
                or mode not in (5, 6)
                or hour >= 24
                or minute >= 60
            ):
                raise ValueError("Bad Minamoto inclined alarm")
            self.slots[slot] = bytes((hour, minute, week, mode))
        else:
            raise ValueError(f"Unexpected Minamoto P2 frame {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared:
            return None
        if (
            name == "fault:link_loss"
            and self.lost_hold
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The held key lost its link before the next refresh and both release attempts."
        if error == "ServiceValidationError":
            for slot in (1, 2):
                if name == f"button:minamoto_enable_alarm_{slot}" and detail == (
                    f"Home Assistant has no saved schedule for alarm slot {slot}. "
                    "Set its time and wake position first."
                ):
                    return "A fresh entry has no saved schedule to enable before the first set."
            if name == "alarm:duplicate_time" and detail == (
                "Alarm slot 1 already uses this time or wake position. "
                "Give each active alarm its own time and wake position."
            ):
                return (
                    "Slot 1 already uses this time, even though the weekdays and position differ."
                )
        return None


def _alarm(
    slot: int, hour: int = 0, minute: int = 0, *days: int, enabled: bool = True
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "slot": slot,
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "weekdays": list(days),
                "wake_action": f"memory_{slot}",
                "time_provided": enabled,
                "confirm_custom_position": enabled,
                "record_identity": None,
                "reference_time": "local_start",
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "minamoto" or route.variant not in ("p1", "p2"):
        return None
    # Name/variant chooses the format independently of the discovered transport.
    services = route.layout.get("services", {})
    uart = services.get("6e400001" + _NUS, ())
    writers = [char for char in uart if char == _UART_WRITE]
    writers.extend(char for char in services.get("0000ffe5" + _BASE, ()) if char == _FFE_WRITE)
    replies = [char for char in uart if char == _UART_NOTIFY]
    replies.extend(char for char in services.get("0000ffe0" + _BASE, ()) if char == _FFE_NOTIFY)
    if (writers, replies) not in (([_UART_WRITE], [_UART_NOTIFY]), ([_FFE_WRITE], [_FFE_NOTIFY])):
        return None
    writer, status = writers[0], replies[0]
    regular = route.variant == "p1"
    properties = route.layout.get("properties", {})
    write = "write" if regular else "write-without-response"
    default = properties.get("*", (write, "notify"))
    if write not in properties.get(writer, default) or not {"notify", "indicate"}.intersection(
        properties.get(status, default)
    ):
        return None
    first = (7, 45) if regular else (8, 10)
    days = (0, 1, 2, 3, 4) if regular else (0,)
    return Recipe(
        _Receiver(route.variant, writer, status),
        observe_after_notify=("alarm_reports",),
        lease_control="head_up",
        renew=(1200, 800),
        extra={
            "alarm:set_1": _alarm(1, *first, *days),
            "alarm:duplicate_time": _alarm(2, *first, 5),
            "alarm:set_2": _alarm(2, 22, 37, 5),
            "alarm:disable_1": _alarm(1, enabled=False),
            "alarm:disable_2": _alarm(2, enabled=False),
            "fault:link_loss": method("hold_control", "head_up", 1200),
            "alarm:enable_saved_1": press("minamoto_enable_alarm_1"),
            "alarm:enable_saved_2": press("minamoto_enable_alarm_2"),
            "alarm:once": _alarm(1, 3, 0),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
            **({
                "stop_during_save": stop(method("program_memory", 1), scheduled=True, after_s=1),
            } if route.sid == "minamoto" else {}),
        },
        loss_after_ms=450,
    )
