"""Morpheus Bed 1.0.0 (1), P1 UI selector 1 and single-box reports.

ANALYSIS.md E04–E08 and analysis.json pin the transport, builders and report
layouts. Initial values come from rx_massage_single and rx_alarm_enabled.
The timer counts down in synthetic seconds. Cycling, intensity steps and
mode order are simulation choices, as is echoing the stored alarm fields
with the inverse enabled flag. No alarm firing, motion reports or device
acknowledgments were established. Replies arrive at model write completion.
"""

from datetime import datetime

from . import Notify, Recipe, Route

_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_STATUS = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_STOP = bytes.fromhex("05 02 00 00 00 00 00")
_SECOND_RECORD = bytes(7)
_POSITION_CONTROLS = frozenset((
    0x00000001, 0x00000002, 0x00000004, 0x00000008,  # Head and foot
    0x08000000, 0x00001000, 0x00008000, 0x00002000, 0x00004000, 0x00010000,
    0x00020000, 0x08001000,  # Light and the Flat + Zero Gravity memory chord
))
_MASSAGE_CONTROLS = {
    0x00000100: "toggle",
    0x00000200: "timer",
    0x00000C00: "intensity_up",
    0x01800000: "intensity_down",
    0x10000000: "mode_next",
    0x04000000: "mode_previous",
}
_MODES = (0, 3, 6)
_TIMER_SECONDS = (600, 1200, 1800)


class Morpheus:
    def __init__(self) -> None:
        self.subscribed = False
        self.clock: datetime | None = None
        self._timer = 0
        self._massage_until_ms = 600_000
        self._intensity = 4
        self._mode = 2
        self._alarm = bytes.fromhex("01 04 03 07 1e 00 01")

    def _massage(self, control: str, now_ms: int) -> None:
        match control:
            case "toggle":
                self._massage_until_ms = (
                    now_ms if self._massage_until_ms > now_ms
                    else now_ms + 1000 * _TIMER_SECONDS[self._timer]
                )
            case "timer":
                self._timer = (self._timer + 1) % len(_TIMER_SECONDS)
                self._massage_until_ms = now_ms + 1000 * _TIMER_SECONDS[self._timer]
            case "intensity_up":
                self._intensity = min(255, self._intensity + 1)
            case "intensity_down":
                self._intensity = max(0, self._intensity - 1)
            case "mode_next":
                self._mode = (self._mode + 1) % len(_MODES)
            case "mode_previous":
                self._mode = (self._mode - 1) % len(_MODES)

    def _massage_report(self, now_ms: int) -> bytes:
        seconds = max(0, (self._massage_until_ms - now_ms + 999) // 1000)
        first = b"\x01" + seconds.to_bytes(2, "big") + bytes((self._intensity, _MODES[self._mode], 0, 0))
        return b"\xa5\x0b\x0e" + first + _SECOND_RECORD

    def _set_clock(self, data: bytes) -> None:
        weekday, day, hour, minute, second, year, month = data
        clock = datetime(2000 + year, month, day, hour, minute, second)
        if clock.isoweekday() % 7 != weekday:
            raise ValueError("inconsistent Morpheus clock weekday")
        self.clock = clock

    def _set_alarm(self, data: bytes) -> None:
        repeat, wake, hour, minute, reserved, disabled, selector = data
        if wake not in (0, 1, 2, 3, 4, 5, 8, 9) or hour >= 24 or minute >= 60:
            raise ValueError("invalid Morpheus alarm fields")
        if reserved != 0 or disabled not in (0, 1) or selector != 1:
            raise ValueError("invalid Morpheus alarm flag or selector")
        self._alarm = bytes((1, repeat, wake, hour, minute, 0, 1 - disabled))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.subscribed = False
            return b""
        if action == "subscribe" and uuid == _STATUS:
            self.subscribed = True
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError("unexpected Morpheus GATT operation")

        if data == b"\x00\xb0":
            if self.subscribed:
                notify(_STATUS, self._massage_report(now_ms))
        elif data == b"\x00\xc0":
            if self.subscribed:
                notify(_STATUS, b"\xa5\x0c\x0e" + self._alarm + _SECOND_RECORD)
        elif len(data) == 9 and data[:2] == b"\x07\x04":
            self._set_clock(data[2:])
        elif len(data) == 9 and data[:2] == b"\x07\x05":
            self._set_alarm(data[2:])
        elif data != _STOP:
            if len(data) != 7 or data[:2] != b"\x05\x02" or data[6] != 1:
                raise ValueError(f"invalid Morpheus control {data.hex()}")
            mask = int.from_bytes(data[2:6], "big")
            if mask in _MASSAGE_CONTROLS:
                self._massage(_MASSAGE_CONTROLS[mask], now_ms)
            elif mask not in _POSITION_CONTROLS:
                raise ValueError(f"unknown Morpheus control {data.hex()}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "morpheus" or route.variant is not None or route.sid != "morpheus":
        return None
    # A 03:00 alarm resolves to tomorrow in UTC and today in Kathmandu.
    alarm = {
        "enabled": True, "hour": 3, "minute": 0, "weekdays": [], "wake_action": "reading",
        "reference_time": "local_start", "record_identity": None,
    }
    return Recipe(Morpheus(), extra={
        "probe:alarm_once": {"method": "configure_alarm", "args": [{"alarm": alarm}], "kwargs": {}},
        "probe:massage_expiry": {
            "entity": "button", "key": "morpheus_refresh_massage", "action": "press",
            "before": {"wait_ms": 1_800_000},
        },
    })
