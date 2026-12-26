"""Glideaway Motion, com.ore.bedding.glideawaymontion 1.0.3 (11), revision 01.

P1 C01–C31 describe four manual layouts, the key runner, release pair,
alarm and local calendar quirks. N1–N5 (including R01-F01) supply the
timer and alarm parser shapes. The initial alarm, readback on each query,
timer progression, reply timing, ATT modes and link loss are synthetic.
No positions or acknowledgements are decoded. HA also releases the combined
movement and light keys whose UP handlers the app omits.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps, stop

from . import Notify, Recipe, Route

_BASE = "-0000-1000-8000-00805f9b34fb"
_TX = "0000ffe9" + _BASE
_RX = "0000ffe4" + _BASE
_QUERY = bytes.fromhex("e28003009a")
_STOP = bytes.fromhex("e6fe16000000000005")
_INITIAL_ALARMS = {
    "memory_1": bytes.fromhex("ed8003061e0411000000000000000056"),  # V26
    "memory_2": bytes.fromhex("ed8003173b80130000000000000000aa"),  # V27
}
_COMMON = {1, 2, 4, 8, 0x08000000, 0x8000, 0x1000, 0x2000, 0x4000}
_EXTRAS = {0x20000, 0x0C00, 0x01800000, 0x10000000, 0x04000000, 0x200, 0x100}
_LAYOUTS = {
    "motion_400": _COMMON | {5, 10},
    "motion_450": _COMMON | {64, 128},
    "motion_500": _COMMON | {5, 10, 64, 128} | _EXTRAS,
    "motion_600": _COMMON | {16, 32, 64, 128} | _EXTRAS,
}
_MASSAGE_PROBES = (
    "massage_off",
    "massage_mode_step",
    "massage_intensity_up",
    "massage_intensity_down",
    "massage_wave_frequency_up",
    "massage_wave_frequency_down",
)


class Glideaway:
    loss_deadline_ms = 900  # Next refresh, then both delayed release attempts.

    def __init__(self, model: str, *, initial_alarm: str = "memory_1") -> None:
        self.model = model
        self.subscribed = False
        self.key = 0
        self.second_stop = False
        self.second_query = False
        self.last_ms = 0
        self.rtc: datetime | None = None
        self.alarm = _INITIAL_ALARMS[initial_alarm]
        self.timer = 255
        self.interrupted = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted = self.key == 1
            self.subscribed = self.second_stop = self.second_query = False
            self.key = 0
            self.rtc = None
        elif action == "before":
            if self.key or self.second_stop or self.second_query:
                raise ValueError("unfinished release or alarm query pair")
            self.rtc = None  # A standalone sync cannot prepare a later alarm.
        elif action == "subscribe" and uuid == _RX:
            self.subscribed = True
        elif action == "write" and uuid == _TX and self.subscribed:
            self._write(data, now_ms - self.last_ms, notify)
            self.last_ms = now_ms
        else:
            raise ValueError(f"unexpected Glideaway {action} on {uuid}")
        return b""

    def _write(self, data: bytes, elapsed: int, notify: Notify) -> None:
        if sum(data) % 256 != 255:
            raise ValueError("invalid Glideaway checksum")
        if self.rtc is not None and not data.startswith(b"\xed\x80\x03"):
            raise ValueError("unexpected operation between RTC and alarm")
        if self.second_stop and data != _STOP:
            raise ValueError("missing second release")
        if self.second_query and data != _QUERY:
            raise ValueError("missing second alarm query")
        if (self.key or self.second_stop) and elapsed < 300:
            raise ValueError("early refresh or release")
        if data == _STOP:
            self.key = 0
            self.second_stop = not self.second_stop
        elif len(data) == 9 and data[:3] == b"\xe6\xfe\x16" and data[7] == 0:
            key = int.from_bytes(data[3:7], "little")
            if key not in _LAYOUTS[self.model]:
                raise ValueError("key absent on this Glideaway model")
            if self.key and self.key != key:
                raise ValueError("key changed without release")
            if not self.key and key in (0x100, 0x200):
                self._timer(key, notify)
            self.key = key
        elif self.key:
            raise ValueError("missing key release")
        elif data == _QUERY:
            if self.second_query and elapsed < 200:
                raise ValueError("early second alarm query")
            self.second_query = not self.second_query
            notify(_RX, self.alarm)
        elif len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            year, month, day, hour, minute, second = data[3:9]
            self.rtc = datetime(1900 + year, month + 1, day + 1, (hour + 1) & 255, minute, second)
        elif len(data) == 16 and data[:3] == b"\xed\x80\x03" and data[7:15] == bytes(8):
            self._program_alarm(data, elapsed)
        else:
            raise ValueError("unknown Glideaway frame")

    def _program_alarm(self, data: bytes, elapsed: int) -> None:
        now = self.rtc
        if now is None or elapsed < 300:
            raise ValueError("alarm requires a preceding RTC and 300 ms delay")
        hour, minute, day, wake = data[3:7]
        # The app advances the bit when the chosen time is still ahead.
        bit = (now.isoweekday() + ((hour, minute) > (now.hour, now.minute))) % 7
        if any(data[3:7]) and (
            hour > 23 or minute > 59 or day != 1 << bit or wake not in (0, 0x11, 0x13)
        ):
            raise ValueError("invalid Glideaway alarm fields")
        self.alarm = data
        self.rtc = None

    def _timer(self, key: int, notify: Notify) -> None:
        # One change per press. Raw 10 immediately after raw 1 exercises
        # the app's comparison of displayed minutes to unscaled codes.
        self.timer = 255 if key == 0x100 else {255: 1, 1: 10, 10: 2, 2: 3, 3: 1}[self.timer]
        if self.timer == 1:
            notify(_RX, b"\xe7\xfe" + bytes(6) + b"\x01\x00")
        elif self.timer in (10, 255):
            notify(_RX, b"\xed\xfe" + bytes(12) + bytes((self.timer, 0)))
        else:
            frame = b"\xf4\xfe" + bytes(17) + bytes((self.timer, 0, 0, 0))
            if self.timer == 3:
                notify(_RX, frame[:18])
                notify(_RX, frame[18:])
            else:
                notify(_RX, frame)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.model == "motion_600"
            and self.interrupted
            and declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Not connected to Glideaway Motion"
        ):
            return "The injected disconnect interrupts back-up before the second refresh."
        if declared or error != "ValueError":
            return None
        if (
            self.model != "motion_600"
            and name in ("head_up", "head_down")
            and detail == f"{self.model} has no tilt control"
        ):
            return "The separate neck-tilt probe is only available on Motion 600."
        if self.model in ("motion_400", "motion_450"):
            if name == "lights_toggle" and detail == "Only Motion 500 and 600 have light controls":
                return "Motion 400 and 450 have no under-bed light."
            if (
                name in _MASSAGE_PROBES
                and detail == "Only Motion 500 and 600 have massage controls"
            ):
                return "Motion 400 and 450 have no massage controls."
        return None


def _alarm(hour: int, minute: int, preset: str, *, enabled: bool = True) -> Description:
    return method(
        "configure_clock_alarm",
        enabled=enabled,
        weekdays=[],
        hour=hour,
        minute=minute,
        preset=preset,
    )


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "glideaway_motion"
        or not route.variant
        or route.variant not in _LAYOUTS
        or _TX not in services.get("0000ffe5" + _BASE, ())
        or _RX not in services.get("0000ffe0" + _BASE, ())
        or not {"write", "write-without-response"}.intersection(props.get(_TX, ()))
        or "notify" not in props.get(_RX, ())
    ):
        return None
    query = press("glideaway_motion_query_alarm")
    fault = route.variant == "motion_600"
    extra = {
        "alarm:memory_a": _alarm(6, 30, "memory_1"),
        "alarm:read_a": query,
        "alarm:memory_b": _alarm(2, 45, "memory_2"),
    }
    if fault:
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:back_up"] = method("move_back_up")
    extra["alarm:read_b"] = query
    extra["alarm:no_preset"] = _alarm(1, 0, "none")
    extra["alarm:read_no_preset"] = query
    if route.variant == "motion_500":
        extra["timer:cycle"] = steps(*(method("massage_mode_step") for _ in range(4)))
        extra["timer:off"] = method("massage_off")
    extra["alarm:disable"] = _alarm(0, 0, "none", enabled=False)
    extra["alarm:read_disabled"] = query
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.sid == "glideaway_motion":
        extra["stop_during_save"] = stop(method("program_memory", 1), scheduled=True, after_s=1)
    return Recipe(
        Glideaway(
            route.variant, initial_alarm=route.receiver_options.get("initial_alarm", "memory_1")
        ),
        extra=extra,
        renew=(1200, 800),
        loss_after_ms=150 if fault else None,
    )
