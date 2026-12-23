"""Casper Base 1.0.8 and S&S Base 1.0.3 receivers.

Casper's partial com.richmat.casperbase report proves the PRO/MAX subset
only. S&S uses com.richmat.silksnow's corrected report and Dec 5 addendum.
Only CORE, ENHANCED and PREMIER are fresh S&S choices. Saved indices 31
and 9 exercise its separate countdown and repeat-alarm pages.

GATT properties, immediate notification timing, light and alarm replies,
and the link drops are synthetic. Both common parsers accept a motor index,
status and angle. The simulated head key drives index 1 at one unit per
100 ms. Status 1 at the second delivered press and status 2 at release
are synthetic samples. Physical axis mapping and calibration are unverified. The integration exposes finite cover pulses on these routes.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, cover, method

from . import FiniteProbe, Notify, Recipe, Route
from ._richmat_layouts import Link, endpoint

BED_TYPES = ("casper_base", "silksnow")

# PRO's 3f/40 is lumbar. MAX's is pillow, with lumbar on 41/42.
_CASPER = {
    "casperpro": "24 25 26 27 3f 40 31 3c 2b 2e 45 46 58 59 64 65 66 69 47 48 4c 4e 5f 61 63",
    "caspermax": "24 25 26 27 3f 40 41 42 31 3c 50 75 2b 2e 45 46 58 59 64 65 66 69 5e 48 4c 4e 5f 61 63",
}
# S&S off_24/28/30. A three-second massage text press emits 00, not a save.
_PRESETS = "31 58 64 45 66 59 65 46 69 2e 2b 2f 2c 30 2d"
_MASSAGE = "4c 4e 48 5e 5f 63 61 00"
_SILK = {
    "slikcore": f"24 25 26 27 29 2a {_PRESETS}",
    "slikenhanced": f"24 25 26 27 3f 40 75 {_PRESETS} {_MASSAGE}",
    "slikpremier": f"24 25 26 27 3f 40 41 42 3c 75 {_PRESETS} {_MASSAGE}",
    "hushl400": f"24 25 26 27 41 42 75 {_PRESETS} {_MASSAGE}",
    # S&S command-catalog 8d53d1. Preserve the D8 catalog probe, no audio reply.
    "nisconxc303": f"24 25 26 27 29 2a d8 31 46 69 45 66 2e 2b {_MASSAGE}",
}
_MOTION = bytes.fromhex("24 25 26 27 29 2a 3f 40 41 42")
_TAP_RELEASE = (0x4C, 0x4E)
_P1 = ("00", "01", "01", "01")
_P2 = ("6e02010071", "6e08010178", "6e0a000179", "6e15010185")
_CALENDAR = bytes.fromhex("6e200d080301")
_UNAVAILABLE = "This S&S Base product does not offer that control."
_OFFLINE = "The bed is not connected. Check that it is powered on and in range, then try again."
_REFUSAL = {
    "error": "ValueError",
    "detail": "No supported writable Casper Base service",
    "detach_client": True,
}
_MAX_MOTOR_PROBES = {
    f"{axis}_{action}"
    for axis in ("lumbar", "pillow", "neck", "tilt", "hip", "bed_height")
    for action in ("up", "down", "stop")
}
_PRO_METHODS = {
    "head_stop",
    *(f"{axis}_{action}" for axis in ("back", "legs", "feet") for action in ("up", "down", "stop")),
}
_PRO_CONTROLS = {
    "stop_all",
    "preset_flat",
    "memory_recall_1",
    "memory_program_1",
    *(
        f"cover:{axis}_{action}"
        for axis in ("back", "legs", "lumbar")
        for action in ("open", "close", "stop")
    ),
    *(
        f"stop:{axis}_{action}"
        for axis in ("back", "legs", "lumbar")
        for action in ("open", "close")
    ),
    *(f"massage_timer_{n}" for n in (10, 20, 30)),
    *(
        f"button:casper_{action}{suffix}"
        for action in ("tvposition", "loungeposition", "antisnoring", "zerogravity")
        for suffix in ("", "_save")
    ),
    *(
        f"button:casper_{key}"
        for key in (
            "lightboard",
            "massageheadinstensitystrengthen",
            "massagefootinstensitystrengthen",
            "massagemodechange",
            "massagemodealloff",
        )
    ),
}


def _checked(data: bytes) -> bool:
    return data.startswith(b"\x6e") and sum(data[:-1]) & 255 == data[-1]


def _report(group: int, item: int, fields: bytes) -> bytes:
    # Inbound length follows 20. Outbound records put it before 20.
    body = bytes((0x6E, 0x20, len(fields) + 7, group, item, 2)) + fields
    return body + bytes((sum(body) & 255,))


class Base:
    def __init__(self, product: str, link: Link, *, rejected: bool) -> None:
        self.product = product
        self.link = link
        self.silk = product in _SILK
        self.keys = bytes.fromhex((_SILK if self.silk else _CASPER)[product])
        self.white = product in {"caspermax", "slikpremier", "slikenhanced", "hushl400"}
        self.repeat = product == "nisconxc303"
        self.refusal = _REFUSAL if rejected else None
        self.subscribed = False
        self.startup = _P1 if link.name == "n1" else _P2
        self.stage = 0
        self.last_ms = -100
        self.active: int | None = None
        self.began_ms = 0
        self.angle = self.start_angle = 35
        self.low: int | None = None
        self.alarms: dict[int, bytes] = {}
        self.lost_moving = False
        self.loss_deadline_ms = (
            {"hushl400": 207, "casperpro": 307}.get(product) if link.name == "w1" else None
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.active is not None:
                raise ValueError("Missing STOP before next control")
            if not self.refusal and (
                self.stage < len(self.startup) + self.repeat or self.low is not None
            ):
                raise ValueError("Incomplete setup or countdown")
        elif action == "disconnect":
            self.lost_moving = self.active == 0x24
            self.active = self.low = None
            self.subscribed = False
            self.stage = 0
            self.last_ms = -100
        elif (
            action == "subscribe"
            and uuid == self.link.rx
            and not self.subscribed
            and not self.refusal
        ):
            self.subscribed = True
        elif action == "write" and self.subscribed and uuid == self.link.tx:
            if now_ms - self.last_ms < 100:
                raise ValueError("Write before next 100 ms queue tick")
            self._write(data, now_ms, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("Unexpected Base GATT operation")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.stage < len(self.startup):
            if data.hex() != self.startup[self.stage]:
                raise ValueError("Unexpected Base startup order")
            # Nordic sends the same 01 three times. Only the ordered setup
            # sequence disambiguates these synthetic capability reports.
            if self.stage == 1 and self.silk:
                notify(self.link.rx, bytes.fromhex("6e09010078"))
            elif self.stage == 2 and (self.white or self.repeat):
                notify(self.link.rx, bytes.fromhex("6e0e00037f"))
            self.stage += 1
            return
        if self.repeat and self.stage == len(self.startup):
            self._calendar(data)
            self.stage += 1
            return

        if self.low is not None:
            if len(data) != 5 or data[1] != 6 or not _checked(data):
                raise ValueError("Expected countdown high word")
            minutes = data[2] * 256 + self.low
            if minutes == data[3] == 0:
                reply = "6e07010278"
            elif (
                self.product == "hushl400"
                and 1 <= minutes <= 1440
                and data[3] in bytes.fromhex("58 45 59 46 2e 2f 30")
            ):
                reply = "6e07010177"
            else:
                raise ValueError("Invalid countdown or wake position")
            self.low = None
            notify(self.link.rx, bytes.fromhex(reply))
            return

        if self.link.name == "n1" and len(data) == 1:
            self._key(data[0], now_ms, notify)
        elif (
            self.link.name != "n1"
            and len(data) == 5
            and data[1:3] == b"\x01\x00"
            and _checked(data)
        ):
            self._key(data[3], now_ms, notify)
        elif self.active is not None:
            raise ValueError("Setting before STOP")
        elif self.white and len(data) == 10 and data[:3] == b"\x6e\x0c\xff":
            if data[5:7] != b"\x6e\x0d" or not _checked(data[:5]) or not _checked(data[5:]):
                raise ValueError("Invalid white light pair")
            if self.silk:
                notify(self.link.rx, _report(3, 1, b"\x00\x01"))
        elif not _checked(data):
            raise ValueError("Invalid Base checksum")
        elif self.silk and not self.repeat and len(data) == 5 and data[1] == 5 and data[3] == 0:
            self.low = data[2]
        elif self.white and len(data) == 5 and data[1] == 11:
            if data[2:4] == b"\x00\x00":
                raise ValueError("Unlimited light duration requires FFFF")
        elif self.repeat:
            self._extended(data, notify)
        else:
            raise ValueError(f"Unknown {self.product} frame {data.hex()}")

    def _motor_sample(self, now_ms: int, status: int, notify: Notify) -> None:
        if self.active not in (0x24, 0x25):
            return
        travel = (now_ms - self.began_ms) // 100
        delta = travel if self.active == 0x24 else -travel
        self.angle = max(0, min(90, self.start_angle + delta))
        # Both common parsers accept an unchecked trailer. Index 1 is synthetic.
        notify(self.link.rx, bytes((0x6E, 0x90, 0x34 | status, self.angle, 0)))

    def _key(self, code: int, now_ms: int, notify: Notify) -> None:
        if code == 0x6E:
            self._motor_sample(now_ms, 2, notify)
            self.active = None
        elif code not in self.keys:
            raise ValueError(f"Key {code:02x} unavailable on {self.product}")
        elif self.active is not None:
            if code != self.active or code not in _MOTION:
                raise ValueError("Key changed or zone repeated before STOP")
            if self.last_ms == self.began_ms:
                self._motor_sample(now_ms, 1, notify)
        elif code in _MOTION or code in _TAP_RELEASE:
            self.active = code
            self.began_ms = now_ms
            self.start_angle = self.angle
        elif self.silk and code == 0x75:
            notify(self.link.rx, _report(3, 1, b"\x00\x00"))

    @staticmethod
    def _calendar(data: bytes) -> None:
        if len(data) != 13 or not data.startswith(_CALENDAR) or not _checked(data):
            raise ValueError("Invalid S&S local clock")
        year, month, day, hour, minute, second = data[6:12]
        datetime(1970 + year, month, day, hour, minute, second)

    def _extended(self, data: bytes, notify: Notify) -> None:
        if data.startswith(_CALENDAR):
            self._calendar(data)
            return
        if data.hex() == "6e2008050100009c":
            for fields in self.alarms.values():
                notify(self.link.rx, _report(5, 1, fields))
            return
        if len(data) < 8 or data[1] != 0x20 or data[2] != len(data) or data[5] != 1:
            raise ValueError("Invalid S&S record")
        kind, item, fields = data[3], data[4], data[6:-1]
        if kind == 5 and item == 1 and len(fields) == 6:
            slot, reserved, hour, minute, mode, _mask = fields
            if not (
                1 <= slot <= 7
                and reserved == 0
                and hour < 24
                and minute < 60
                and mode in (0x46, 0x45, 0x2E)
            ):
                raise ValueError("Invalid NXC303 repeat alarm")
            self.alarms[slot] = fields
        elif kind == 5 and item == 2 and len(fields) == 1 and 1 <= fields[0] <= 7:
            self.alarms.pop(fields[0], None)
        elif kind == 4 and fields[0] == 0:
            if item == 2 and len(fields) == 3:
                # Request is a big-endian minute count. Reply uses 60*hi+lo.
                minutes = int.from_bytes(fields[1:])
                if minutes not in (5, 8, 10, 13, 15, 18, 21, 24, 27, 30, 120, 210, 300, 390, 480):
                    raise ValueError("Invalid RGB timer")
                fields = bytes((0, *divmod(minutes, 60)))
            elif (
                item == 5
                and len(fields) == 3
                and int.from_bytes(fields[1:]) in (0x102, 0x103, 0x105, 0x201, 0x202, 0x203, 0x204)
            ) or (item == 6 and len(fields) == 1):
                return
            elif not (
                (item == 1 and len(fields) == 4) or (item == 4 and fields[1:] in (b"\0", b"\1"))
            ):
                raise ValueError("Invalid S&S RGB control")
            notify(self.link.rx, _report(4, item, fields))
        else:
            raise ValueError("Unknown S&S record")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.product == "caspermax" and not declared and error == "unsupported" and not detail:
            if name in _MAX_MOTOR_PROBES:
                return "MAX exposes pillow and lumbar via its head and lumbar covers, with no other auxiliary motors"
            if name in {"preset_zero_g", "preset_anti_snore", "preset_tv", "massage_off"}:
                return "MAX uses its catalog buttons for these actions"
            if name in {"massage_toggle", "lights_toggle"}:
                return "No generic toggle on the MAX light and massage pages"
        if self.refusal:
            if (
                not declared
                and name == "connect"
                and (error, detail) == (_REFUSAL["error"], _REFUSAL["detail"])
            ):
                return "Casper discovery requires WRITE even if write without response is available"
            if name in (_PRO_CONTROLS if declared else _PRO_METHODS) and (error, detail) == (
                "BedNotConnectedError",
                _OFFLINE,
            ):
                return "The rejected PRO setup left no Bluetooth link for this control"
        if not declared and name in {"head_up", "head_down"}:
            if self.product == "casperpro" and (error, detail) == (
                "ValueError",
                "Action unavailable for the selected product",
            ):
                return "PRO has back, feet and lumbar but no separate pillow"
            if self.product in {"slikcore", "slikenhanced", "nisconxc303"} and (error, detail) == (
                "ServiceValidationError",
                _UNAVAILABLE,
            ):
                return "This S&S motor list has no separate pillow"
        if (
            self.silk
            and not declared
            and (error, detail) == ("ServiceValidationError", _UNAVAILABLE)
        ):
            if name == "lights_on" and self.white:
                return "White light turns on by color, with no standalone power-on opcode"
            if name == "sync_clock" and not self.repeat:
                return "Only the S&S repeat-alarm products synchronize local time"
        if (
            self.product == "slikcore"
            and not declared
            and name in {"lights_on", "lights_off", "light_color"}
            and (error, detail)
            == (
                "ServiceValidationError",
                "The bed has not reported its light controls on this connection. Reconnect and try again.",
            )
        ):
            return "CORE has neither a light page nor a bed light key"
        if (
            declared
            and name == "alarm:set"
            and self.product in {"slikcore", "slikenhanced", "slikpremier"}
            and (error, detail)
            == (
                "ServiceValidationError",
                "This S&S Base product has no wake positions for creating an alarm.",
            )
        ):
            return "Fresh S&S products have an empty alarm picker even with a clock reply"
        if (
            declared
            and name == "fault:link_loss"
            and self.loss_deadline_ms is not None
            and self.lost_moving
            and (error, detail) == ("BedNotConnectedError", _OFFLINE)
        ):
            return "The link dropped during the next head refresh"
        return None


def _alarm(enabled: bool, **fields: object) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "weekdays": [],
                "reference_time": "local_start",
                "record_identity": None,
                **fields,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    product = route.variant
    if route.bed_type not in BED_TYPES or not product:
        return None
    if product not in (_CASPER if route.bed_type == "casper_base" else _SILK):
        return None
    props = route.layout.get("properties", {})
    link = endpoint(route)
    # The original PRO probes advertise all six candidate writers. Their
    # first service is Nordic, with explicit roles on its two characteristics.
    if product == "casperpro" and "*" in props:
        service = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
        tx, rx = (f"6e40000{i}-b5a3-f393-e0a9-e50e24dcca9e" for i in (2, 3))
        services = route.layout.get("services", {})
        if (
            next(iter(services), None) != service
            or services[service] != [tx, rx]
            or props.get(rx) != ["notify"]
        ):
            return None
        link = Link("n1", service, tx, rx)
    if link is None:
        return None
    writable = "write" in props.get(link.tx, props.get("*", ()))
    if not writable and not (
        product == "casperpro"
        and "write-without-response" in props.get("*", ())
        and all(
            "write" not in props.get(uuid, props["*"])
            for chars in route.layout["services"].values()
            for uuid in chars
        )
    ):
        return None
    bed = Base(product, link, rejected=not writable)
    if not writable:
        return Recipe(bed)
    extra: dict[str, Description] = {}
    observe: dict[str, tuple[str, ...]] = {}
    if bed.white or bed.repeat:
        extra["light:color"] = method("set_light_color", {"tuple": [18, 52, 86]})
    if bed.silk:
        if product != "slikcore":
            extra["massage:long"] = method("hold_control", "MassageModeChange", 3000)
        if bed.repeat:
            extra["alarm:set"] = _alarm(
                True, hour=7, minute=30, wake_action="zero_g", weekdays=[0], slot=1
            )
            extra["alarm:read"] = method("refresh_alarms")
            extra["alarm:delete"] = _alarm(False, slot=1)
            extra["alarm:empty"] = method("refresh_alarms")
        else:
            extra["alarm:set"] = _alarm(True, hour=8, minute=4, wake_action="zero_g")
    if bed.loss_deadline_ms is not None:
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:back"] = method("move_back_down")
        if product == "hushl400":
            extra["alarm:restore"] = _alarm(True, hour=3, minute=0, wake_action="last_saved")
            observe = dict.fromkeys(
                ("alarm:set", "alarm:restore", "alarm:cancel"), ("legacy_alarm",)
            )
    if bed.silk and not bed.repeat:
        extra["alarm:cancel"] = _alarm(False, time_provided=False)
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        finite=FiniteProbe(cover("back", "open"), 375, 245),
        extra=extra,
        observe_after=observe,
        loss_after_ms=150 if "fault:link_loss" in extra else None,
    )
