"""마이저모벨 (com.okin.meisemobell) 1.2.8 (30), unit 140 and December 5 addendum.

This is the two-asset Meisemobell app, separate from meise.motion. E3–E9
define the keys, clock, alarms and notification fields. Starting schedules,
opaque reply bytes, immediate readback and retention over a simulated link
loss are synthetic. There are no angle reports or massage requests.
"""

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps, stop

from . import Notify, Recipe, Route

_BASE = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
# Each asset binds both GATT roles, including the writer's no-response mode.
_ROLES = {
    "15_22_15a": ("0000ffe5" + _BASE, "0000ffe9" + _BASE, "0000ffe0" + _BASE, "0000ffe4" + _BASE),
    "24_xx_xx": ("6e400001" + _NUS, "6e400002" + _NUS, "6e400001" + _NUS, "6e400003" + _NUS),
}
# Live five-byte key bodies, excluding STOP and the special reset stream.
_KEYS = {
    "15_22_15a": {
        "0100000000",
        "0200000000",
        "0400000000",
        "0800000000",
        "0080000000",
        "0000010000",
        "0000040000",
        "0040000000",
        "0010000000",
        "0000000800",
        "0000020000",
    },
    "24_xx_xx": {
        "0000000100",
        "0000000200",
        "0000000400",
        "0000000800",
        "0000800000",
        "0001000000",
        "0004000000",
        "0000400000",
        "0000100000",
        "0800000000",
        "0002000000",
    },
}
_TABLE = b"\xed\x80\x03"
_QUERY_SLOT = {b"\x00\xc0": 1, b"\x00\xd0": 2}


class _Receiver:
    loss_write_count = 2
    loss_deadline_ms = 600

    def __init__(self, route: str) -> None:
        self.p1 = route == "15_22_15a"
        _, self.writer, _, self.status = _ROLES[route]
        self.keys = _KEYS[route]
        self.reset = "0010000800" if self.p1 else "0800100000"
        self.alarms = (
            {1: bytes.fromhex("061e8211"), 2: bytes.fromhex("072d8413")}
            if self.p1
            else {1: bytes.fromhex("061e8205"), 2: bytes(4)}
        )
        self.subscribed = False
        self.clocked = False
        self.held: str | None = None
        self.release_due: int | None = None
        self.reset_count = 0
        self.lost_hold = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held or self.release_due is not None or self.reset_count not in (0, 31):
                raise ValueError("Meisemobell key still active at the next command")
            self.reset_count = 0
            if not self.clocked:
                raise ValueError("Missing Meisemobell startup clock")
        elif action == "disconnect":
            self.lost_hold = self.held is not None
            self.subscribed = self.clocked = False
            self.held = self.release_due = None
            self.reset_count = 0
        elif action == "subscribe" and uuid == self.status:
            self.subscribed = True
        elif action == "write" and uuid == self.writer and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected Meisemobell {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.p1 and sum(data) & 255 != 255:
            raise ValueError("Invalid Meisemobell checksum")
        if self.p1 and len(data) == 9 and data.startswith(b"\xe6\xfe\x16"):
            self._key(data[3:8].hex(), now_ms)
        elif not self.p1 and len(data) == 7 and data.startswith(b"\x05\x02"):
            self._key(data[2:].hex(), now_ms)
        elif self.held or self.release_due is not None or self.reset_count:
            raise ValueError("Meisemobell setting before key release")
        elif self.p1 and len(data) == 10 and data.startswith(b"\xe7\x80\x01"):
            year, month, day, hour, minute, second = data[3:9]
            datetime(1900 + year, month + 1, day, hour, minute, second)
            self.clocked = True
        elif not self.p1 and len(data) == 9 and data.startswith(b"\x07\x04"):
            year, month, day, weekday, hour, minute, second = data[2:]
            if datetime(2000 + year, month, day, hour, minute, second).isoweekday() != weekday:
                raise ValueError("Invalid Meisemobell clock weekday")
            self.clocked = True
        elif not self.clocked:
            raise ValueError("Meisemobell alarm before startup clock")
        elif self.p1 and data == b"\xe1\x80\x03\x9b":
            notify(self.status, _TABLE + self.alarms[1] + self.alarms[2] + b"\x00")
        elif not self.p1 and (slot := _QUERY_SLOT.get(data)):
            hour, minute, week, mode = self.alarms[slot]
            notify(
                self.status, bytes((0xA5, 11 + slot, 0, 0, week, mode, hour, minute, 0, bool(week)))
            )
        else:
            self._set_alarm(data)

    def _key(self, key: str, now_ms: int) -> None:
        if not self.clocked:
            raise ValueError("Meisemobell control before startup clock")
        if self.reset_count == 31:
            raise ValueError("Meisemobell reset already completed")
        if key == "0000000000":
            self.held = None
            self.reset_count = 0
            if self.release_due is None:
                self.release_due = now_ms + 100
            elif now_ms == self.release_due:
                self.release_due = None
            else:
                raise ValueError("Meisemobell requires two STOPs 100 ms apart")
        elif self.release_due is not None or self.held not in (None, key):
            raise ValueError("Meisemobell switched keys before STOP")
        elif key == self.reset:
            # Reset alone ends after 31 writes, without the gesture's STOP pair.
            self.reset_count += 1
        elif key in self.keys and not self.reset_count:
            self.held = key
        else:
            raise ValueError(f"Unexpected Meisemobell key {key}")

    def _set_alarm(self, data: bytes) -> None:
        if self.p1 and len(data) == 16 and data.startswith(_TABLE) and data[11:15] == bytes(4):
            records = {1: data[3:7], 2: data[7:11]}
            modes = (28, 17, 19, 13, 16, 15)
        elif not self.p1 and len(data) == 9 and data[0] == 7 and data[1] in (5, 6):
            if data[2:] != bytes(7) and (data[6:] != b"\x00\x01\x00" or not data[2]):
                raise ValueError("Bad Meisemobell slot flags")
            records = {data[1] - 4: data[4:6] + data[2:4]}
            modes = (9, 5, 6, 1, 4, 3)
        else:
            raise ValueError(f"Unexpected Meisemobell frame {data.hex()}")
        for hour, minute, week, mode in records.values():
            if hour >= 24 or minute >= 60 or week == 128 or (week and mode not in modes):
                raise ValueError("Bad Meisemobell alarm fields")
        self.alarms.update(records)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_hold
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The 600 ms refresh finds the original link gone during a held key."
        return None


def _set(
    slot: int, hour: int, minute: int, wake: str, *days: int, enabled: bool = True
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
                "wake_action": wake,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "meisemobell" or route.variant is None or route.variant not in _ROLES:
        return None
    tx_service, tx, rx_service, rx = _ROLES[route.variant]
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    default = props.get("*", ("write-without-response", "notify"))
    if (
        services.get(tx_service, ()).count(tx) != 1
        or services.get(rx_service, ()).count(rx) != 1
        or "write-without-response" not in props.get(tx, default)
        or not {"notify", "indicate"}.intersection(props.get(rx, default))
    ):
        return None
    first = 1 if route.variant == "15_22_15a" else 2
    return Recipe(
        _Receiver(route.variant),
        lease_control="head_up",
        renew=(1200, 800),
        extra={
            "alarm:monday": _set(first, 6, 30, "memory_1", 0),
            "alarm:tuesday": _set(3 - first, 7, 45, "memory_2", 1),
            "fault:link_loss": method("hold_control", "head_up", 1200),
            "alarm:once": _set(first, 3, 0, "tv"),
            "alarm:refresh": press("meisemobell_refresh_alarms"),
            "alarm:disable": _set(first, 3, 0, "tv", enabled=False),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
            **({
                "stop_during_save": stop(method("hold_control", "memory_1", 5000), scheduled=True, after_s=1),
            } if route.sid == "meisemobell" else {}),
        },
        loss_after_ms=450,
    )
