"""Sleeptime 1.0.1 (2), com.okin.sleeptime, selector table and 45 vectors.

The alarm and massage parsers support A5 status and ED alarm replies. Reply
timing, initial values, massage steps/countdown, link loss and retained
settings are synthetic. Motion and the light have no incoming state.
"""

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_STOP = bytes.fromhex("05020000000000")
_BASE = {1, 2, 4, 8, 0x2000, 0x8000, 0x10000, 0x40000}
_PRESETS = {0x1000, 0x4000, 0x08000000}
_EXTRA = {0x10, 0x20, 0x40, 0x80}
_HELD = {
    "205": _BASE | _PRESETS,
    "402": _BASE | _PRESETS | _EXTRA,
    "404": _BASE | _EXTRA | {0x50, 0xA0},
    "405": _BASE | _PRESETS | _EXTRA,
}
# Index in the status tail (mode, raw head, raw foot), synthetic step.
_ADJUST = {
    0x10000000: (0, 1),
    0x04000000: (0, -1),
    0x800: (1, 2),
    0x800000: (1, -2),
    0x400: (2, 2),
    0x01000000: (2, -2),
}


class Sleeptime:
    loss_deadline_ms = 300

    def __init__(self, selector: str) -> None:
        self.selector = selector
        self.subscribed = False
        self.held: bytes | None = None
        self.lost_lift = False
        self.alarm = bytes.fromhex("0408061e0001")
        self.massage = [0, 0, 0]
        self.until_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_lift = self.held == bytes.fromhex("05020000005001")
            self.held = None
            self.subscribed = False
        elif action == "before":
            if self.held is not None:
                raise ValueError("Sleeptime control ended without STOP")
        elif action == "subscribe" and uuid == _RX:
            self.subscribed = True
        elif action != "write" or uuid != _TX or not self.subscribed:
            raise ValueError("Expected a subscribed Sleeptime UART link")
        elif self.held is not None and data not in (self.held, _STOP):
            raise ValueError("Sleeptime control changed before STOP")
        elif data == b"\x00\xb0":
            remaining = self._remaining(now_ms)
            notify(_RX, b"\xa5\x0b\x0e\x00" + remaining.to_bytes(2) + bytes(self.massage))
        elif data == b"\x00\xc0":
            notify(_RX, b"\xa5\x0c\x0e\x00" + self.alarm)
        elif data == _STOP:
            self.held = None
        elif data.startswith(b"\x05\x02") and len(data) == 7:
            self._control(data, now_ms)
        elif data.startswith(b"\x07\x04") and len(data) == 9:
            year, month, day, weekday, hour, minute, second = data[2:]
            if datetime(2000 + year, month, day, hour, minute, second).isoweekday() % 7 != weekday:
                raise ValueError("Wrong Sleeptime Sunday-zero weekday")
        elif data.startswith(b"\x07\x05") and len(data) == 9:
            mask, mode, hour, minute, reserved, enabled, tail = data[2:]
            if (
                mode not in {1, 2, 3, 4, 5, 6, 8, 9}
                or self.selector == "404"
                and mode in {1, 3}
                # Bit 7 repeats the chosen days. Without it one day is set, once.
                or (mask <= 0x80 and mask not in (1, 2, 4, 8, 16, 32, 64))
                or hour >= 24
                or minute >= 60
                or reserved
                or enabled > 1
                or tail
            ):
                raise ValueError("Invalid Sleeptime alarm")
            report = bytes((mask, mode, hour, minute, 0, enabled))
            if report != self.alarm:
                self.alarm = report
                notify(_RX, b"\xed\x80\x03\x00" + report)
        else:
            raise ValueError(f"Invalid Sleeptime frame {data.hex()}")
        return b""

    def _remaining(self, now_ms: int) -> int:
        if now_ms >= self.until_ms:
            self.massage = [0, 0, 0]
            return 0
        return (self.until_ms - now_ms + 999) // 1000

    def _control(self, data: bytes, now_ms: int) -> None:
        key, active = int.from_bytes(data[2:6]), data[6]
        if active == 1 and key == 0x20000:
            return  # Light is a single write.
        if (active == 1 and key in _HELD[self.selector]) or (
            active == 0 and key == 0x08001000 and self.selector != "404"
        ):
            self.held = data
            return
        if active or key not in {0x100, 0x200, *_ADJUST}:
            raise ValueError(f"Unexpected Sleeptime {self.selector} key {data.hex()}")
        remaining = self._remaining(now_ms)
        if key == 0x100:
            self.massage = [0, 0, 0] if remaining else [3, 3, 6]
            self.until_ms = 0 if remaining else now_ms + 601_000
        elif key == 0x200:
            band = (remaining + 599) // 600
            self.until_ms = now_ms + (band % 3 + 1) * 600_000
        else:
            index, step = _ADJUST[key]
            self.massage[index] = max(0, min(255, self.massage[index] + step))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.selector == "404"
            and self.lost_lift
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The 404 lift lost its link between the initial write and the next refresh."
        if (
            not declared
            and self.selector == "404"
            and name in {"preset_zero_g", "preset_tv", "preset_flat"}
            and error == "ServiceValidationError"
            and detail == f"Contract Test Bed does not support {name.removeprefix('preset_')}."
        ):
            return "The 404 position page has no TV, Zero-G or Flat button. Flat remains an alarm choice."
        return None


def _alarm(*, days: tuple[int, ...] = (), **settings: object) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "weekdays": list(days),
                "reference_time": "local_start",
                "record_identity": None,
                **settings,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    selector = route.variant
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write-without-response", "notify"))
    if (
        route.bed_type != "sleeptime"
        or selector is None
        or selector not in _HELD
        or _TX not in chars
        or _RX not in chars
        or "write-without-response" not in props.get(_TX, default)
        or not {"notify", "indicate"}.intersection(props.get(_RX, default))
    ):
        return None
    extra = {
        "alarm:once": _alarm(enabled=True, hour=21, minute=7, wake_action="flat"),
        "massage:off": method("massage_toggle"),
    }
    if selector == "205":
        # The frozen ED reply uses Sunday and Monday. The disable vector
        # carries Tuesday's memory-2 settings from the preceding read.
        extra["alarm:two_days"] = _alarm(
            enabled=True, days=(0, 6), hour=7, minute=45, wake_action="flat"
        )
        extra["alarm:tuesday"] = _alarm(
            enabled=True, days=(1,), hour=23, minute=59, wake_action="memory_2"
        )
        extra["alarm:clear_tuesday"] = _alarm(enabled=False, time_provided=False)
    if selector == "404":
        extra.update(
            {
                "fault:link_loss": method("hold_control", "bed_height_up", 1000),
                "after_reconnect:lower": method("hold_control", "bed_height_down", 700),
                "after_reconnect:alarm": press("sleeptime_query_alarm"),
            }
        )
    position = "preset_reading" if selector == "404" else "preset_flat"
    extra["stop:running_position"] = steps(method(position), method("stop_all"))
    return Recipe(
        Sleeptime(selector),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=150 if selector == "404" else None,
    )
