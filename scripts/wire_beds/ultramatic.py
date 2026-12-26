"""com.okin.ultramaticSmartBed 1.1.2, command and parser tables with UMS-A001.

The two initial records, massage steps, persistence, immediate replies to queries
and link loss are synthetic. No acknowledgement or motor-position parser is known.
"""

from __future__ import annotations

from datetime import datetime, time

from scripts.wire_calls import Description, method, press, steps, stop

from . import Notify, Recipe, Route

BED_TYPES = ("ultramatic_smart_bed",)
_SUFFIX = "-b5a3-f393-e0a9-e50e24dcca9e"
_SERVICE = "6e400001" + _SUFFIX
_TX = "6e400002" + _SUFFIX
_RX = "6e400003" + _SUFFIX
_STOP = bytes.fromhex("05020000000000")
_MASSAGE = bytes.fromhex("00b0")
_ALARM = bytes.fromhex("00c0")
# Little-endian key masks from the app's fixed map, including FLAT + ZG.
_HELD = {
    *(1 << bit for bit in range(24, 32)),
    0x40,
    0x80,
    0x100000,
    0x800000,
    8,
    0x100,
    0x400,
    0x100008,
    0x200,  # Light also gets a release after a single write.
}
_STEPS = {
    0x80000: (4, 1),
    0x8000: (4, -1),  # head
    0x40000: (5, 1),
    1: (5, -1),  # foot
    0x10: (3, 1),
    4: (3, -1),  # wave
}


def _bcd(value: int) -> int:
    if value >> 4 > 9 or value & 15 > 9:
        raise ValueError("invalid Ultramatic BCD")
    return 10 * (value >> 4) + (value & 15)


class Ultramatic:
    # Next refresh after the 7 ms write and 300 ms pause, then 100 ms cleanup.
    loss_deadline_ms = 407

    def __init__(self, side: int, header: bytes) -> None:
        if (
            type(side) is not int
            or side not in (0, 1, 2)
            or header not in (b"\xed\x80\x03", b"\xa5\x0c\x0e")
        ):
            raise ValueError("invalid Ultramatic side or alarm header")
        self.side = side
        self.targets = (1, 2) if side == 0 else (side,)
        self.header = header
        self.massage = {
            1: bytearray.fromhex("01025803020100"),
            2: bytearray.fromhex("0204b001030200"),
        }
        self.alarms = {1: bytes.fromhex("01ff0106300001"), 2: bytes.fromhex("02020322450000")}
        self.subscribed = self.ready = self.lost_hold = False
        self.held = b""
        self.pending: tuple[bytes, ...] = ()

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("wrong Ultramatic UART service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held:
                raise ValueError("Ultramatic missing global release")
            if self.pending:
                raise ValueError("Ultramatic missing status query")
        elif action == "disconnect":
            self.lost_hold = self.held == bytes.fromhex("050200000001") + bytes([self.side])
            self.subscribed = self.ready = False
            self.held = b""
            self.pending = ()
        elif action == "subscribe" and uuid == _RX:
            self.subscribed = True
        elif action != "write" or uuid != _TX or not self.subscribed:
            raise ValueError("Ultramatic requires UART subscription before writes")
        elif self.held and data not in (self.held, _STOP):
            raise ValueError("Ultramatic changed key before global release")
        elif self.pending and data not in self.pending:
            raise ValueError("Ultramatic missing status query")
        elif len(data) == 9 and data.startswith(b"\x07\x04"):
            year, month, day, weekday, hour, minute, second = map(_bcd, data[2:])
            date = datetime(2000 + year, month, day, hour, minute, second)
            if date.isoweekday() % 7 != weekday:
                raise ValueError("Ultramatic clock weekday mismatch")
            self.ready = True
        elif not self.ready:
            raise ValueError("Ultramatic missing startup clock")
        elif data == _MASSAGE:
            self.pending = ()
            notify(_RX, b"\xa5\x0b\x0e" + self.massage[1] + self.massage[2])
        elif data == _ALARM:
            self.pending = ()
            notify(_RX, self.header + self.alarms[1] + self.alarms[2])
        elif data == _STOP:
            self.held = b""
        elif not data or data[-1] != self.side:
            raise ValueError("wrong Ultramatic side")
        elif len(data) == 7 and data.startswith(b"\x05\x02"):
            key = int.from_bytes(data[2:6], "little")
            if key in _HELD:
                self.held = data
            else:
                self._massage(key)
                self.pending = (_MASSAGE,)
        elif len(data) == 9 and data.startswith(b"\x07\x05"):
            # UMS-A001: wake type at byte 3, selector at byte 8. RX starts with side.
            if (
                # Bit 7 repeats the chosen days. Without it one day is set, once.
                (data[2] <= 0x80 and data[2] not in (1, 2, 4, 8, 16, 32, 64))
                or data[3] not in (1, 2, 3)
                or data[6]
                or data[7] > 1
            ):
                raise ValueError("invalid Ultramatic alarm fields")
            time(_bcd(data[4]), _bcd(data[5]))
            for side in self.targets:
                self.alarms[side] = bytes([side]) + data[2:8]
            self.pending = (data, _ALARM)  # Only the same submission may repeat.
        else:
            raise ValueError("unknown Ultramatic frame")
        return b""

    def _massage(self, key: int) -> None:
        for side in self.targets:
            record = self.massage[side]
            if key in _STEPS:
                field, delta = _STEPS[key]
                record[field] += delta
            elif key in (0x10000, 0x20000):
                seconds = int.from_bytes(record[1:3], "big")
                if key == 0x10000:
                    seconds = 0 if seconds else 600
                else:
                    seconds = (seconds + 600) % 2400
                record[1:3] = seconds.to_bytes(2, "big")
            else:
                raise ValueError("unknown Ultramatic key")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_hold
            and (name, error, detail)
            == (
                "fault:link_loss",
                "ConnectionError",
                "Ultramatic connection changed or disconnected",
            )
        ):
            return "The injected loss interrupts HEADUP before its next refresh."
        return None


def _alarm(hour: int, minute: int, days: int, wake: int, enabled: bool = True) -> Description:
    return {
        "service": "ultramatic.set_alarm",
        "data": {
            "hour": hour,
            "minute": minute,
            "days": days,
            "type_code": wake,
            "enabled": enabled,
        },
    }


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant is not None:
        return None
    side = route.entry_data.get("cb24_bed_selection", 0)
    header = bytes.fromhex(route.receiver_options.get("alarm_header", "ed8003"))
    bed = Ultramatic(side, header)
    # The audit's three unequal wake/selector pairs, plus a local one-shot.
    extra = {
        "alarm:corrected": (
            _alarm(0, 1, 1, 3),
            _alarm(22, 45, 32, 2, False),
            _alarm(5, 7, 64, 1),
        )[side],
        "alarm:once": _alarm(2, 45, 128, 2),
    }
    drop = route.receiver_options.get("drop_hold", False)
    if drop:
        extra["fault:link_loss"] = method("hold_control", "HEADUP", 1000)
        extra["after_reconnect:alarm"] = press("ultramatic_query_alarm")
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.sid == "ultramatic_smart_bed":
        extra["stop_during_save"] = stop(method("program_memory", 1), scheduled=True, after_s=1)
        extra["stop_after_save_threshold"] = stop(
            method("hold_control", "M1", 12000), scheduled=True, after_s=6.5,
        )
    return Recipe(
        bed,
        connect=("async_discover_capabilities", "async_on_connect"),
        extra=extra,
        renew=(1200, 800),
        lease_control="HEADUP",
        loss_after_ms=50 if drop else None,
    )
