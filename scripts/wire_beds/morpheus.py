"""Morpheus Bed 1.0.0 (1), com.okin.morpheus, A127 report, recheck and N1/N2 records.

Use the shipped selector 0, never a physical side inferred from a numeric ID.
The original single-box case starts with rx_massage_single and rx_alarm_enabled.
The two-record case starts with rx_massage_side and rx_alarm_paired. Key effects,
timer steps, immediate query replies, address and retention over a simulated
drop are synthetic. The app supplies neither timer units nor a position parser.
"""

from datetime import datetime

from scripts.wire_calls import method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_STOP = bytes.fromhex("05020000000000")
# Only the Positions page keys and its Flat + ZG chord require release.
_HELD = {
    "05020000000100",
    "05020000000200",
    "05020000000400",
    "05020000000800",
    "05020000100000",
    "05020000800000",
    "05020800000000",
    "05020001000000",
    "05020000200000",
    "05020000400000",
    "05020002000000",
    "05020800100000",
}
_LEVELS = (1, 3, 6)  # The report's codes for the three strengths.


class _Receiver:
    loss_write_count = 2
    loss_deadline_ms = 600

    def __init__(self, two_records: bool) -> None:
        self.two_records = two_records
        self.subscribed = self.clocked = self.lost_hold = False
        self.held: bytes | None = None
        self.timer, self.mode, self.intensity = (1201, 5, 3) if two_records else (600, 4, 6)
        self.alarm = bytes.fromhex("01 04 03 07 1e 00 01")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None:
                raise ValueError("Morpheus key crossed a command boundary without STOP")
            if not self.clocked:
                raise ValueError("Missing Morpheus startup clock")
        elif action == "disconnect":
            self.lost_hold = self.held is not None
            self.held = None
            self.subscribed = self.clocked = False
        elif action == "subscribe" and uuid == _RX:
            self.subscribed = True
        elif action == "write" and uuid == _TX and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError(f"Unexpected Morpheus {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.held is not None and data not in (self.held, _STOP):
            raise ValueError("Morpheus changed keys before STOP")
        if len(data) == 9 and data[:2] == b"\x07\x04":
            year, month, day, weekday, hour, minute, second = data[2:]
            local = datetime(2000 + year, month, day, hour, minute, second)
            if local.isoweekday() % 7 != weekday:
                raise ValueError("Invalid Morpheus clock weekday")
            self.clocked = True
        elif not self.clocked:
            raise ValueError("Morpheus control before startup clock")
        elif data == _STOP:
            self.held = None
        elif data.hex() in _HELD:
            self.held = data
        elif data == b"\x00\xb0":
            # Every control addresses both sides, so their records match. The other
            # record appears first here, and last on alarm reports.
            state = self.timer.to_bytes(2, "big") + bytes((self.mode, self.intensity, 0, 0))
            records = (
                b"\x02" + state + b"\x01" + state
                if self.two_records
                else b"\x01" + state + bytes(7)
            )
            notify(_RX, b"\xa5\x0b\x0e" + records)
        elif data == b"\x00\xc0":
            other = b"\x02" + self.alarm[1:] if self.two_records else bytes(7)
            notify(_RX, b"\xa5\x0c\x0e" + self.alarm + other)
        elif len(data) == 9 and data[:2] == b"\x07\x05":
            week, wake, hour, minute, zero, enabled, selector = data[2:]
            if (
                not week & 127
                or wake not in (0, 1, 2, 3, 4, 5, 8, 9)
                or hour >= 24
                or minute >= 60
                or zero
                or enabled > 1
                or selector != 0
            ):
                raise ValueError("Invalid Morpheus alarm fields")
            self.alarm = bytes((1, week, wake, hour, minute, 0, enabled))
        else:
            self._massage(data.hex())

    def _massage(self, key: str) -> None:
        # Synthetic transitions between the documented display buckets. No ticking clock.
        match key:
            case "05020000010000":
                self.timer = 0 if self.timer else 600
            case "05020000020000":
                self.timer = next((t for t in (600, 1200, 1201) if t > self.timer), 0)
            case "050200000c0000":
                self.intensity = next((v for v in _LEVELS if v > self.intensity), _LEVELS[-1])
            case "05020180000000":
                self.intensity = max((v for v in _LEVELS if v < self.intensity), default=_LEVELS[0])
            case "05021000000000":
                self.mode += 1
            case "05020400000000":
                self.mode -= 1
            case _:
                raise ValueError(f"Unexpected Morpheus key {key}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_hold
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped during the hold, before its next refresh and global release."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "morpheus" or route.variant is not None:
        return None
    roles = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write-without-response", "notify"))
    two_records = route.receiver_options.get("two_records", False)
    if (
        not isinstance(two_records, bool)
        or route.entry_data.get("morpheus_receiver") != "AA:BB:CC:DD:EE:FF"
        or roles.count(_TX) != 1
        or roles.count(_RX) != 1
        or "write-without-response" not in props.get(_TX, default)
        or not {"notify", "indicate"}.intersection(props.get(_RX, default))
    ):
        return None
    once = {
        "enabled": True,
        "hour": 3,
        "minute": 0,
        "wake_action": "reading",
        "weekdays": [],
        "reference_time": "local_start",
        "record_identity": None,
    }
    return Recipe(
        _Receiver(two_records),
        renew=(1200, 800),
        extra={
            "alarm:once": method("configure_alarm", {"alarm": once}),
            "fault:link_loss": method("hold_control", "back_up", 1200),
            "after_reconnect:alarm": press("morpheus_refresh_alarm"),
            "stop:running_flat": steps(method("preset_flat"), method("stop_all")),
        },
        loss_after_ms=450,
    )
