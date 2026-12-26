"""ENSO Sleep Control, com.richmat.enso2 1.0.7 (8), November freeze.

CONTROL_BINDINGS, COMMANDS and audit A01–A04 define these sampled layouts.
This models delivered keys and a matching END. E3RM armed program and held
recall use the successful worker path. The app's fast-UP race is unresolved.
The bed has no evidenced motion reports. Installed accessories, initial LED
state, a rejected aroma save and link loss are synthetic receiver conditions.
"""

from dataclasses import dataclass
from typing import ClassVar, NamedTuple

from scripts.wire_calls import method, press, set_value, steps

from . import Notify, Recipe, Route
from ._richmat_layouts import ALL_OFF, Link, Remote

# Utils$4 checks this order, including when the first service is incomplete.
_SIG = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_FIXED = (
    Link(
        "w1",
        "0000fee9" + _SIG,
        "d44bc439-abfd-45a2-b575-925416129600",
        "d44bc439-abfd-45a2-b575-925416129601",
    ),
    Link(
        "w2",
        "0000fee9-0000-1000-8000-00805f9b34bb",
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    Link("n1", "6e400001" + _UART, "6e400002" + _UART, "6e400003" + _UART),
    Link("w4", "0000fff0" + _SIG, "0000fff2" + _SIG, "0000fff1" + _SIG),
)
_WRITES = {"write", "write-without-response"}
_NOTIFY = {"indicate", "notify"}
_INIT = bytes.fromhex("6e02010071")
_ALARM = bytes.fromhex("6e08010178")
_LED = bytes.fromhex("6e0a000179")
_AROMA = bytes.fromhex("6e1a000088")
_LIGHT = (bytes.fromhex("6e0e00017d"), bytes.fromhex("6e0e00037f"))
_END = 0x6E

# Short and long keys from these layouts only. Status 1 and E3RM unarmed
# memory recall can repeat until END. Other keys here are single attempts.
_HEAD_FEET = bytes.fromhex("24 25 26 27")
_COMBINED = _HEAD_FEET + bytes.fromhex("29 2a")
_OLD = bytes.fromhex("34 37 36 41 38 39")
_MOTOR_3 = _HEAD_FEET + bytes.fromhex("3f 40")
_REMOTES = {
    "E3RM": Remote(
        _COMBINED + bytes.fromhex("5b 5c 2e 2f 30 b2"), bytes.fromhex("2b 2c 2d b3 3c bc bd")
    ),
    "6BRM": Remote(_COMBINED),
    "TWRM": Remote(_COMBINED, b"\x31"),
    "BTRM": Remote(_HEAD_FEET, bytes.fromhex("31 2e 2b"), modes=3),
    "BCRM": Remote(_HEAD_FEET, bytes.fromhex("31 45")),
    "U3RM": Remote(
        _HEAD_FEET, bytes.fromhex("31 2e 2b 3c 45 66 46 69 58 64 59 65 6b 6a 48 4c 4e 5f 63 61")
    ),
    "A9RM": Remote(_MOTOR_3, bytes.fromhex("31 2e 2b 2f 2c 3c 45 66 46 69 58 64 48 4c 4e 5f")),
    "Y6RM": Remote(
        _MOTOR_3,
        bytes.fromhex("31 2e 2b 2f 2c 3c 45 66 46 69 48 4c 4e"),
        timers=bytes.fromhex("5e 5f 63 61"),
    ),
}
# U3RM tags 51/52 follow the most recent qualified preset UP (A04).
_SELECTED = {
    0x6B: 0x3F,
    0x6A: 0x3F,
    0x45: 0x41,
    0x66: 0x41,
    0x46: 0x41,
    0x69: 0x41,
    0x58: 0x41,
    0x64: 0x41,
    0x59: 0x71,
    0x65: 0x71,
}
# The sampled alarm plans use ZG, and A9RM can combine it with both zones (A03).
_WAKE = {"BCRM": (0x45,), "A9RM": (0x45, 0x79), "Y6RM": (0x45,)}


def _link(route: Route) -> Link | None:
    services = route.layout["services"]
    props = route.layout["properties"]
    for link in _FIXED:
        if link.service not in services:
            continue
        chars = services[link.service]
        if (
            link.tx in chars
            and link.rx in chars
            and _WRITES.intersection(props.get(link.tx, ()))
            and _NOTIFY.intersection(props.get(link.rx, ()))
        ):
            return link
        return None
    if not route.entry_data.get("enso2_property_fallback") or len(services) < 3:
        return None
    service = list(services)[2]
    if service == "0000ffe0-0000-1000-8000-00805f9b34fb":
        return None  # Separate group administration endpoint.
    tx = rx = None
    for char in services[service]:
        if _WRITES.intersection(props[char]):
            tx = char
        if "read" in props[char] or _NOTIFY.intersection(props[char]):
            rx = char
    if tx and rx and _NOTIFY.intersection(props[rx]):
        return Link("property", service, tx, rx)
    return None


class _Key(NamedTuple):
    mode: int
    code: int


@dataclass
class _Bed:
    loss_deadline_ms: ClassVar[int] = 220  # Next 6BRM tick at 170, then 50 ms release delay.
    layout: str
    link: Link
    remote: Remote
    light_on: bool
    no_light: bool
    aroma: bool
    subscribed: bool = False
    startup: tuple[bytes, ...] = ()
    active: _Key | None = None
    selected_up: int = 0x3F
    alarm_low: int | None = None
    alarm_accepted: bool = False
    aroma_step: int = 0
    reject_first: bool = True
    lost_moving: bool = False

    @property
    def raw(self) -> bool:
        return self.link.name in {"n1", "property"}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.startup:
                raise ValueError("Incomplete ENSO startup")
            if self.active is not None or self.alarm_low is not None or self.aroma_step:
                raise ValueError("ENSO command missing END or accessory frames")
        elif action == "subscribe" and uuid == self.link.rx:
            self.subscribed = True
            self.startup = (
                *(() if self.raw else (_INIT,)),
                *((_ALARM,) if self.layout in _WAKE else ()),
                _LED,
                _AROMA,
            )
        elif action == "disconnect":
            self.lost_moving = self.active is not None and self.active.code in self.remote.held
            self.active = None
            self.subscribed = False
            self.aroma_step = 0
            self.alarm_low = None
        elif action == "write" and self.subscribed and uuid == self.link.tx:
            if self.startup:
                self._startup(data, notify)
            elif reply := self._write(data):
                notify(self.link.rx, reply)
        else:
            raise ValueError(f"Unexpected ENSO GATT {action} on {uuid}")
        return b""

    def _startup(self, data: bytes, notify: Notify) -> None:
        if data != self.startup[0]:
            raise ValueError("Unexpected ENSO startup query")
        self.startup = self.startup[1:]
        if data == _ALARM:
            if self.layout == "Y6RM":
                # v14 split notification. BCRM's status 7 opens Alarm without a reply.
                notify(self.link.rx, bytes.fromhex("6e0901"))
                notify(self.link.rx, bytes.fromhex("0078"))
            elif self.layout == "A9RM":
                notify(self.link.rx, bytes.fromhex("6e09010078"))
        elif data == _LED and not self.no_light:
            notify(self.link.rx, _LIGHT[self.light_on])
        elif data == _AROMA and self.aroma:
            notify(self.link.rx, bytes.fromhex("6e1a000189"))

    @staticmethod
    def _validate(data: bytes) -> None:
        if len(data) != 5 or data[0] != 0x6E or sum(data[:4]) % 256 != data[4]:
            raise ValueError("Invalid ENSO framing or checksum")

    def _write(self, data: bytes) -> bytes:
        if self.active is not None:
            return self._key(data)
        if self.alarm_low is not None or self.aroma_step:
            self._validate(data)
            return self._alarm(data) if self.alarm_low is not None else self._aroma(data)
        if len(data) == 10 and not self.no_light:
            self._validate(data[:5])
            self._validate(data[5:])
            if data[:3] != b"\x6e\x0c\xff" or data[5:7] != b"\x6e\x0d":
                raise ValueError("Invalid ENSO RGB pair")
            return b""
        if len(data) == 5:
            self._validate(data)
            if data[1] == 5 and self.layout in _WAKE:
                return self._alarm(data)
            if data[1] == 0x1B and self.aroma:
                return self._aroma(data)
            if data[1] == 0x0B and not self.no_light and int.from_bytes(data[2:4], "big") <= 300:
                return b""
            # Y6RM popup writes a complete frame even on raw receivers, without END.
            if data[1:3] == b"\x01\x00" and data[3] in self.remote.timers:
                return b""
        return self._key(data)

    def _key(self, data: bytes) -> bytes:
        if self.raw and len(data) == 1:
            key = _Key(0, data[0])
        elif not self.raw and data.startswith(b"\x6e\x01"):
            self._validate(data)
            key = _Key(data[2], data[3])
        else:
            raise ValueError("Unexpected ENSO key encoding")
        if key.mode >= self.remote.modes:
            raise ValueError("Unavailable ENSO mode")
        if key.code == _END:
            if self.active is not None:
                if self.active.mode != key.mode:
                    raise ValueError("ENSO END changed mode")
                if self.layout == "U3RM":
                    self.selected_up = _SELECTED.get(self.active.code, self.selected_up)
                self.active = None
            return b""
        held = key.code in self.remote.held or (
            self.layout == "U3RM" and key.code in (self.selected_up, self.selected_up + 1)
        )
        if not held and key.code != ALL_OFF and key.code not in self.remote.taps:
            raise ValueError("Key unavailable on this ENSO layout or motor")
        if self.active is not None and (not held or self.active != key):
            raise ValueError("ENSO key changed before END")
        self.active = key
        if key.code == 0x3C and not self.no_light:
            self.light_on = not self.light_on
            return _LIGHT[self.light_on]
        return b""

    def _alarm(self, data: bytes) -> bytes:
        if self.alarm_low is None:
            if data[1] != 5 or data[3]:
                raise ValueError("Invalid ENSO alarm low byte")
            self.alarm_low = data[2]
            return b""
        minutes = data[2] * 256 + self.alarm_low
        if (
            data[1] != 6
            or (minutes, data[3]) != (0, 0)
            and not (1 <= minutes <= 1440 and data[3] in _WAKE[self.layout])
        ):
            raise ValueError("Invalid ENSO alarm high byte or wake action")
        self.alarm_low = None
        if minutes:
            self.alarm_accepted = True
        return bytes.fromhex("6e07010177" if minutes else "6e07010278")

    def _aroma(self, data: bytes) -> bytes:
        if (
            data[1] != 0x1B + self.aroma_step
            or data[2]
            or not 1 <= data[3] <= (60, 60, 12)[self.aroma_step]
        ):
            raise ValueError("Invalid ENSO aroma sequence or duration")
        self.aroma_step += 1
        if self.aroma_step != 3:
            return b""
        self.aroma_step = 0
        if self.reject_first:
            self.reject_first = False
            return bytes.fromhex("6e1a00038b")
        return bytes.fromhex("6e1a00028a")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_moving
            and self.layout == "6BRM"
            and self.link.name == "n1"
            and declared
            and name == "fault:link_loss"
            and (error, detail)
            == (
                "BedNotConnectedError",
                "The bed is not connected. Check that it is powered on and in range, then try again.",
            )
        ):
            return "The next 6BRM tick needs a live link after the injected disconnect"
        if error != "ServiceValidationError" or not self.subscribed or self.startup:
            return None
        if (
            self.layout == "6BRM"
            and self.link.name == "w1"
            and self.no_light
            and not declared
            and name == "light_color"
            and detail == "The bed has not reported a color light on this connection."
        ):
            return "The receiver did not reply to the color light query"
        if self.layout == "Y6RM" and self.link.name == "property" and declared:
            if (
                self.alarm_accepted
                and name == "alarm:both"
                and detail == "This layout or receiver does not offer the requested alarm."
            ):
                return "Y6RM has preset tags but no massage tags for the alarm"
            if (
                name == "aroma:unavailable"
                and not self.aroma
                and detail == "The bed has not reported an aroma accessory on this connection."
            ):
                return "No aroma presence reply enabled the Y6RM accessory"
        return None


def _alarm(hour: int, minute: int, *, enabled: bool = True, both: bool = False) -> dict:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "time_provided": enabled,
                "reference_time": "local_start",
                "record_identity": None,
                "weekdays": [],
                "wake_action": "zero_g" if enabled else "none",
                "massage_zone": "both" if both else None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    layout = route.variant
    if route.bed_type != "enso2" or layout not in _REMOTES or (link := _link(route)) is None:
        return None
    remote = _REMOTES[layout]
    if layout in {"6BRM", "TWRM"} and link.name in {"n1", "property"}:
        remote = Remote(_OLD, b"\x32" if layout == "TWRM" else b"")
    options = route.receiver_options
    bed = _Bed(
        layout,
        link,
        remote,
        bool(options.get("light_on")),
        bool(options.get("no_light")),
        bool(options.get("aroma")),
    )
    extra = {}
    if layout in _WAKE:
        # v5 at the first virtual instant. The second exercises a different local time.
        extra["alarm:enable"] = _alarm(3, 4) if layout == "BCRM" else _alarm(6, 30)
        if layout in {"A9RM", "Y6RM"}:
            extra["alarm:both"] = _alarm(6, 30, both=True)
        extra["alarm:cancel"] = _alarm(6, 30, enabled=False)
    if layout == "Y6RM":
        extra["aroma:unavailable"] = method("set_aroma", 60, 1, 12)
    if layout == "E3RM" and not bed.no_light:
        extra["rgb:source_vector"] = method("set_light_color", {"tuple": [18, 52, 86]})
    if bed.aroma:
        extra["aroma:save"] = method("set_aroma", 60, 1, 12)
        extra["aroma:retry"] = method("set_aroma", 60, 1, 12)
    if layout == "U3RM":
        for preset in ("zero_gravity", "lounge", "zero_gravity_2"):
            extra[f"selected:{preset}"] = steps(
                press(f"enso2_{preset}"), method("hold_control", "selected_motor_up", 500)
            )
        extra["selected:save_lounge"] = steps(
            press("enso2_lounge_alternate"), method("hold_control", "selected_motor_down", 500)
        )
    if layout == "BTRM":
        extra["mode:2"] = steps(
            set_value("select", "enso2_mode", "mode_2"), method("hold_control", "motor_1_up", 500)
        )
    loss = bool(options.get("link_loss"))
    if loss:
        extra["fault:link_loss"] = method("hold_control", "motor_1_up", 1000)
        extra["fault:recovered"] = method("hold_control", "motor_1_down", 500)
    return Recipe(
        bed,
        lease_control="motor_1_up",
        renew=(1200, 800),
        stop_ms=1375,
        extra=extra,
        loss_after_ms=90 if loss else None,
    )
