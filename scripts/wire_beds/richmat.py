"""Richmat-family capture receivers. See _richmat_layouts for the app-specific keys.

Frozen Android reports: Aeroflex 1.1.0, Aeroflex Bed 1.0.7 corrected-a02,
Aminach Control 1.0.1, Atlas Lift 1.0.2, Avocado 2.0.0, BedTech 2.2.11, Easy Rest 1.1.1,
Jerome's 1.0.3, Purely Sleep 2.0.1, Smart Base 1.3.1, Sven & Son 2.0.1,
Top Care 1.0.0 and Sven 1.0.4, with December corrections and follow-ups.
Legacy Richmat and Casper use docs/beds/richmat.md and literal vectors.

Installed accessories, initial power, responses, latency and stored state
are synthetic. Purely Sleep F0RM uses extended angle reports and Avocado
2.0 uses common ones. Report index, rate, travel and send time are synthetic.
No reported index is assigned a physical axis.

The generic QRRM layouts exercise both GATT write modes. These are
requests made by HA on synthetic characteristics, not hardware observations.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route, _bedflex, _diamond_mattress
from scripts.wire_beds._richmat_layouts import ALL_OFF, Link, Remote, endpoint, handset
from scripts.wire_beds._richmat_rejections import rejection
from scripts.wire_calls import Description, method, press, set_value

_SMART = {"smart_base", "bedtech_bed_control", "richmat_easy_rest"}
_CLASSIC = _SMART | {"richmat_classic_apps"}
_SETTINGS = _SMART | {"aeroflex_bed"}
_AVOCADO = "avocado_plus"
_AVOCADO_2 = "avocado_2"
_PLUS_WAKE = {
    "tv": 0x58,
    "anti_snore": 0x46,
    "zero_g": 0x45,
    "lounge": 0x59,
    "memory_1": 0x2E,
    "memory_2": 0x2F,
}
_JEROME = "jerome_adjustable_base"
_PURELY = "purely_sleep"
BED_TYPES = _CLASSIC | {
    "richmat",
    "bedflex",
    "diamond_mattress",
    "aeroflex",
    "aeroflex_bed",
    "aminach_control",
    "atlas_lift",
    _AVOCADO,
    _AVOCADO_2,
    _JEROME,
    _PURELY,
    "sven",
    "topcare",
}

_EXIT = bytes.fromhex("6e02010071")
_CLOCK = bytes.fromhex("6e08010178")
_LAMP = bytes.fromhex("6e0a000179")
_AROMA = bytes.fromhex("6e1a000088")
_DETECTION = bytes.fromhex("6e9ac000c8")
_CLOCK_PRESENT = bytes.fromhex("6e09010078")
_LIGHT_ON = bytes.fromhex("6e0e00037f")
_LIGHT_OFF = bytes.fromhex("6e0e00017d")
_ALARM_SET = bytes.fromhex("6e07010177")
_ALARM_CANCELLED = bytes.fromhex("6e07010278")
_LIST = bytes.fromhex("6e2008050100009c")
# Fixed RGB examples in each app's own report.
_STRIP_COLORS = {
    "aeroflex_bed": [1, 221, 255],  # V300/V336
    "bedtech_bed_control": [255, 68, 68],  # TX-0443
    "richmat_easy_rest": [255, 0, 128],  # led-rgb-color
    "smart_base": [255, 255, 255],  # RGB-white
}
_CALENDAR = bytes.fromhex("6e200d080301")
_EPOCH = bytes.fromhex("6e200c080201")
_JEROME_REPEAT = {"JERN", "HERN"}


def _checked(body: bytes) -> bytes:
    return body + bytes((sum(body) & 0xFF,))


def _startup(app: str, raw: bool) -> tuple[bytes, ...]:
    if app in {"aminach_control", "atlas_lift"}:
        return _EXIT, _CLOCK, _LAMP
    if app in {_JEROME, _AVOCADO}:
        return _EXIT, _CLOCK, _LAMP, bytes.fromhex("6e15010185")
    if app == _AVOCADO_2:
        return (
            _EXIT, _CLOCK, _LAMP, _AROMA, bytes.fromhex("5e1a000179"), bytes.fromhex("6e01000170"),
            bytes.fromhex("6e2100008f"), bytes.fromhex("6e22000090"), _DETECTION, bytes.fromhex("6e9a000008"),
        )
    if app == _PURELY:
        return (
            _EXIT,
            _CLOCK,
            _LAMP,
            bytes.fromhex("6e2100008f"),
            _DETECTION,
            bytes.fromhex("6e9a000008"),
        )
    if app == "topcare" or (app in _CLASSIC | {"aeroflex_bed"} and not raw):
        return (_EXIT,)
    return ()


class Richmat:
    # F0RM loses the link at 150 ms, between its first and second motor ticks.
    loss_deadline_ms = 200

    def __init__(self, route: Route, link: Link, product: str, remote: Remote) -> None:
        self.app = route.bed_type
        self.link = link
        self.product = product
        self.remote = remote
        self.raw = link.name == "n1"
        self.prefix = {"prefix55": 0x55, "prefixaa": 0xAA}.get(route.variant or "", 0x6E)
        self.stop = 0x5E if product == "qrrm" else 0x6E
        self.lamp = bool(route.receiver_options.get("lamp"))
        self.aroma = bool(route.receiver_options.get("aroma"))
        self.initial_alarm = bool(route.receiver_options.get("initial_alarm_report"))
        self.split_feedback = self.app == _JEROME and bool(route.receiver_options.get("split_feedback"))
        self.angle: int | None = route.receiver_options.get("initial_angle")
        if self.angle is not None and (
            (self.app != _JEROME and product not in {"F0RM", "P4RN", "UTRM", "URRM"})
            or not 0 <= self.angle <= 90
        ):
            raise ValueError("expected a synthetic angle in 0..90")
        self.light_on = True
        self.color: bytes | None = None
        self.timer: int | None = None
        self.alarm: tuple[int, int] | None = None
        self.schedule: bytes | None = bytes.fromhex("0100071e5883") if self.app == _AVOCADO else None
        self.clock: datetime | None = None
        self.aroma_times: tuple[int, ...] = ()
        self._reset()

    def _reset(self) -> None:
        self.subscribed = False
        self.startup = _startup(self.app, self.raw)
        self.active: tuple[int, int] | None = None
        self.started_ms = 0
        self.low: int | None = None
        self.red: int | None = None
        self.aroma_fields: list[int] = []
        self.clock_seen = False
        self.lamp_seen = False
        self.aroma_seen = False
        self.detection_seen = False
        self.calendar_due = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._reset()
        elif action == "before":
            if self.app == "aeroflex":
                # 1.1.0 ends a hold by ceasing its refresh. No release opcode.
                self.active = None
            if (
                self.active
                or self.startup
                or self.low is not None
                or self.red is not None
                or self.aroma_fields
                or self.calendar_due
            ):
                raise ValueError(f"unfinished {self.app} exchange on {self.product}")
        elif (
            action == "subscribe"
            and uuid == self.link.rx
            and self.app not in {"aeroflex", "richmat"}
        ):
            self.subscribed = True
            # Only the accessory discovery fixtures start with a report.
            if self.app in _SMART and self.lamp:
                self._report_light(notify)
            if self.initial_alarm:
                self._report_clock(notify)
        elif action == "write" and uuid == self.link.tx:
            if not self.subscribed and self.app not in {"aeroflex", "richmat"}:
                raise ValueError("write before the notification subscription")
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected {self.app} {action} on {uuid}")
        return b""

    def _report_clock(self, notify: Notify) -> None:
        self.clock_seen = True
        # F07, L03 and L04 precede the clock capability in the same callback.
        feedback = bytes.fromhex("6e200b02010201040206ab 6e903b2a63 6e90ae29d5") if self.split_feedback else b""
        notify(self.link.rx, feedback + _CLOCK_PRESENT)

    def _report_light(self, notify: Notify) -> None:
        self.lamp_seen = True
        notify(self.link.rx, _LIGHT_ON if self.light_on else _LIGHT_OFF)

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.app == _AVOCADO_2 and self.product == "P4RN" and data.startswith((_EPOCH, _CALENDAR)):
            self._time(data, notify)
            return
        if self.startup:
            # Several different Nordic probes collapse to 00 or 01. The
            # startup sequence disambiguates them. A later 00 can be a key.
            query = self.startup[0]
            expected = query[3:4] if self.raw else query
            if data != expected:
                raise ValueError(f"expected startup {expected.hex()}, got {data.hex()}")
            self.startup = self.startup[1:]
            if self.app == _AVOCADO_2 and self.product == "P4RN" and query == _CLOCK:
                if self.clock is None or self.calendar_due:
                    raise ValueError("expected both clock frames before the Avocado probes")
            self.calendar_due = not self.startup and (
                self.app == _AVOCADO or (self.app == _JEROME and self.remote.wake is not None)
            )
            if query == _CLOCK and (self.app not in {_PURELY, _AVOCADO_2, _JEROME} or self.remote.wake):
                self._report_clock(notify)
            if query == _LAMP and (self.lamp or self.app in {"aminach_control", "atlas_lift"}):
                self._report_light(notify)
            if self.app == _AVOCADO and query == bytes.fromhex("6e15010185"):
                notify(self.link.rx, bytes.fromhex("6e16010186"))
            if self.app == _AVOCADO_2 and query == bytes.fromhex("6e9a000008"):
                notify(self.link.rx, bytes.fromhex("6e90000200"))
            if query == _DETECTION:
                self.detection_seen = True
                notify(self.link.rx, bytes.fromhex("6e90c101c0"))
            return

        if self.low is not None or self.red is not None or self.aroma_fields:
            self._continuation(data, notify)
            return

        if self.calendar_due and not data.startswith(_CALENDAR):
            raise ValueError("expected a calendar packet")
        if self.active or not self._setting(data, notify):
            self._key(data, now_ms, notify)

    def _setting(self, data: bytes, notify: Notify) -> bool:
        """Settings use their own framing, even on one-byte remote links."""
        if data == _CLOCK and self.remote.wake and self.app in _CLASSIC | {"aeroflex_bed"}:
            self._report_clock(notify)
        elif self.app in _SETTINGS and data == _LAMP:
            if self.lamp:
                self._report_light(notify)
        elif self.app in _SETTINGS and data == _AROMA:
            if self.aroma:
                self.aroma_seen = True
                notify(self.link.rx, bytes.fromhex("6e1a000189"))
        elif self.aroma_seen and data.startswith(b"\x6e\x1b"):
            self._aroma(data, notify)
        elif self.product == "qrrm" and data.startswith(b"\x04"):
            self._casper(data)
        elif (
            self.lamp_seen
            and self.app in _SETTINGS | {_JEROME, _PURELY}
            and data[:2]
            in (
                b"\x6e\x0b",
                b"\x6e\x0c",
            )
        ):
            self._light(data, notify)
        elif self.clock_seen and data.startswith(b"\x6e\x20"):
            self._time(data, notify)
        elif (
            self.clock_seen
            and (self.remote.wake or self.initial_alarm)
            and self.product not in _JEROME_REPEAT
            and len(data) == 5
            and data[:2] == b"\x6e\x05"
            and data[3] == 0
            and data == _checked(data[:4])
        ):
            self.low = data[2]
        elif (
            len(data) == 5
            and data[:3] == b"\x6e\x01\x00"
            and data[3] in self.remote.timers
            and data == _checked(data[:4])
        ):
            # A D1RM 5E can also be a tap with a release. The first write
            # alone cannot tell us whether a timer actually changed.
            return True
        elif self.detection_seen:
            start = b"\x10" if self.raw else bytes.fromhex("6e88c210c8")
            stop = b"\x00" if self.raw else bytes.fromhex("6e0100006f")
            if self.app == _AVOCADO_2 and data in (start, stop):
                if data == start:
                    notify(self.link.rx, bytes.fromhex("6e90c210d06e90c311d2"))
                else:
                    notify(self.link.rx, bytes.fromhex("6e90c220e0"))
            return data in (start, stop)
        else:
            return False
        return True

    def _sample_motion(self, now_ms: int, notify: Notify) -> None:
        # Synthetic 10 degrees/s, sampled on a refresh each second and
        # again at release. The parser identifies a number, not a physical axis.
        if not self.active or self.angle is None or self.active[1] not in (0x24, 0x25):
            return
        travel = (now_ms - self.started_ms) // 100
        self.started_ms += travel * 100
        step = travel if self.active[1] == 0x24 else -travel
        self.angle = max(0, min(90, self.angle + step))
        if self.app == _AVOCADO_2:
            notify(self.link.rx, _checked(bytes.fromhex("6e9030") + bytes((self.angle,))))
        else:
            notify(self.link.rx, _checked(bytes.fromhex("6e200a0103020100") + bytes((self.angle,))))

    def _key(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.raw and len(data) == 1:
            side, key = 0, data[0]
        elif (
            not self.raw
            and len(data) == 5
            and data[:2] == bytes((self.prefix, 1))
            and data == _checked(data[:4])
        ):
            side, key = data[2:4]
        else:
            raise ValueError(f"invalid {self.app} frame {data.hex()}")
        if side >= self.remote.modes:
            raise ValueError(f"invalid side {side} on {self.product}")
        if key == self.stop and self.app != "aeroflex":
            if self.active and self.active[0] != side:
                raise ValueError("release on the wrong side")
            self._sample_motion(now_ms, notify)
            self.active = None
            return
        if self.active and (self.active != (side, key) or key not in self.remote.held):
            raise ValueError("new control without releasing the previous one")
        if key in self.remote.held:
            if not self.active:
                self.started_ms = now_ms
            elif now_ms - self.started_ms >= 1000:
                self._sample_motion(now_ms, notify)
            self.active = side, key
        elif key in self.remote.taps:
            if self.app in _CLASSIC | {"aeroflex_bed", "sven"}:
                self.active = side, key
            if self.lamp and key == 0x3C and self.app in _SETTINGS:
                self.light_on = not self.light_on
                if self.lamp_seen:
                    self._report_light(notify)
        elif key == ALL_OFF:
            self.active = side, key
        else:
            raise ValueError(f"{self.app} {self.product} has no key {key:02x}")

    def _continuation(self, data: bytes, notify: Notify) -> None:
        if len(data) != 5 or data != _checked(data[:4]):
            raise ValueError("invalid settings continuation")
        if self.low is not None and data[:2] == b"\x6e\x06":
            minutes, action = self.low + (data[2] << 8), data[3]
            self.low = None
            if (minutes, action) == (0, 0):
                self.alarm = None
            elif self.remote.wake and 1 <= minutes <= 1440 and action == self.remote.wake[1]:
                self.alarm = minutes, action
            else:
                raise ValueError("invalid alarm countdown or wake action")
            if self.app != _PURELY:
                notify(self.link.rx, _ALARM_SET if self.alarm else _ALARM_CANCELLED)
        elif self.red is not None and data[:2] == b"\x6e\x0d":
            self.color = bytes((self.red, *data[2:4]))
            self.red = None
        elif self.aroma_fields:
            self._aroma(data, notify)
        else:
            raise ValueError("out-of-order settings continuation")

    def _aroma(self, data: bytes, notify: Notify) -> None:
        index = len(self.aroma_fields)
        if (
            len(data) != 5
            or data[:3] != bytes((0x6E, 0x1B + index, 0))
            or not 1 <= data[3] <= (60, 60, 12)[index]
            or data != _checked(data[:4])
        ):
            raise ValueError("invalid Aeroflex aroma field")
        self.aroma_fields.append(data[3])
        if index == 2:
            self.aroma_times = tuple(self.aroma_fields)
            self.aroma_fields.clear()
            notify(self.link.rx, bytes.fromhex("6e1a00028a"))

    def _time(self, data: bytes, notify: Notify) -> None:
        if data != _checked(data[:-1]):
            raise ValueError("invalid time checksum")
        if self.app in {_AVOCADO, _AVOCADO_2, _JEROME, _PURELY} and len(data) == 13 and data.startswith(_CALENDAR):
            if self.app in {_PURELY, _AVOCADO_2} and not self.calendar_due:
                raise ValueError("Calendar without its epoch")
            self.calendar_due = False
            year, month, day, hour, minute, second = data[6:12]
            self.clock = datetime(1970 + year, month, day, hour, minute, second)
        elif self.app in {_PURELY, _AVOCADO_2} and len(data) == 12 and data.startswith(_EPOCH):
            if (
                not int.from_bytes(data[6:10], "big")
                or not -12 <= int.from_bytes(data[10:11], signed=True) <= 14
            ):
                raise ValueError("invalid Purely Sleep epoch or zone")
            self.calendar_due = True
        elif (
            self.product in _JEROME_REPEAT | {"P4RN"}
            and data.startswith(bytes.fromhex("6e200d050101"))
            and len(data) == 13
        ):
            slot, reserved, hour, minute, action, mask = data[6:12]
            valid_action = action in _PLUS_WAKE.values() if self.app in {_AVOCADO, _AVOCADO_2} else action == 0x58
            if not 1 <= slot <= 7 or reserved or hour >= 24 or minute >= 60 or not valid_action:
                raise ValueError("invalid repeat alarm record")
            self.schedule = bytes((slot, reserved, hour, minute, action, mask))
            if self.app == _AVOCADO_2:
                notify(self.link.rx, _checked(bytes.fromhex("6e200d050102") + self.schedule))
            if self.app == _AVOCADO:
                notify(self.link.rx, _checked(bytes.fromhex("6e200d050103") + self.schedule))
        elif self.app in {_AVOCADO, _AVOCADO_2} and len(data) == 8 and data.startswith(bytes.fromhex("6e2008050201")):
            if self.schedule is None or self.schedule[0] != data[6]:
                raise ValueError("deleting an unreported repeat alarm")
            self.schedule = None
        elif self.app != _AVOCADO_2 and self.product in _JEROME_REPEAT | {"P4RN"} and data == _LIST:
            if self.schedule:
                short = bytes.fromhex("6e20070501029d") if self.split_feedback else b""
                notify(self.link.rx, short + _checked(bytes.fromhex("6e200d050102") + self.schedule))
        else:
            raise ValueError(f"unexpected {self.app} time frame {data.hex()}")

    def _light(self, data: bytes, notify: Notify) -> None:
        if len(data) not in (5, 10) or data[:5] != _checked(data[:4]):
            raise ValueError("invalid light packet")
        if data[1] == 0x0B and len(data) == 5:
            seconds = int.from_bytes(data[2:4], "big")
            if self.app == _PURELY:
                valid = seconds == 0xFFFF or seconds in range(30, 901, 30)
            elif self.app == _JEROME:
                valid = seconds in (0xFFFF, 300, 600, 900)
            elif self.app == "smart_base":
                valid = seconds == 0xFFFF or 1 <= seconds <= 300
            else:
                valid = seconds <= 300
            if not valid:
                raise ValueError("invalid strip timer")
            self.timer = seconds
        elif data[:3] == b"\x6e\x0c\xff" and len(data) == (5 if self.app == _PURELY else 10):
            self.red = data[3]
            if len(data) == 10:
                self._continuation(data[5:], notify)
        else:
            raise ValueError("invalid RGB write")

    def _casper(self, data: bytes) -> None:
        if (
            len(data) < 9
            or data[1] != len(data)
            or data[3:5] != b"\x01\x00"
            or data[-3:-1] != b"\x00\x00"
            or data != _checked(data[:-1])
        ):
            raise ValueError("invalid Casper strip packet")
        value = data[5:-3]
        if data[2] == 1 and len(value) == 3:
            self.color = value
        elif data[2] == 2 and len(value) == 2 and int.from_bytes(value, "big") <= 30:
            self.timer = int.from_bytes(value, "big")
        elif data[2] == 4 and value in (b"\x00", b"\x02"):
            self.light_on = value == b"\x02"
        else:
            raise ValueError("invalid Casper strip command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.app == _JEROME and not declared and error == "ServiceValidationError":
            if name == "preset_lounge" and self.product in {"HARN", "HERN"}:
                return "Elevate models have no Lounge preset"
            if name == "sync_clock" and not self.remote.wake:
                return "Restored models have no clock controls"
        if (
            self.app == _PURELY
            and self.product == "F0RM"
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == (
                "The bed is not connected. Check that it is powered on and in range, then try again."
            )
        ):
            return "F0RM loses the connection before the second motor tick"
        return rejection(
            self.app,
            self.product,
            self.remote,
            nordic=self.link.name == "n1",
            lamp=self.lamp,
            name=name,
            error=error,
            detail=detail,
            declared=declared,
        )


def _alarm(wake: str, *, repeat: bool, enabled: bool, reuse: bool = False, overwrite: bool = False) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 6,
                "minute": 45,
                "weekdays": [0, 2] if repeat else [],
                "slot": 1,
                **({"slot_provided": False} if reuse else {}),
                **({"confirm_slot_overwrite": True} if overwrite else {}),
                "wake_action": wake,
                "confirm_custom_position": True,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type == "bedflex":
        return _bedflex.build(route)
    if route.bed_type == "diamond_mattress":
        return _diamond_mattress.build(route)
    if route.entry_data.get("rmcontrol_product"):
        return None
    if route.bed_type not in BED_TYPES or (link := endpoint(route)) is None:
        return None
    if (selected := handset(route, link)) is None:
        return None
    product, remote = selected
    bed = Richmat(route, link, product, remote)
    extra: dict[str, Description] = {}
    observe: dict[str, tuple[str, ...]] = {}
    if bed.app == _AVOCADO_2 and remote.wake:
        for wake in _PLUS_WAKE:
            extra[f"alarm:set:{wake}"] = _alarm(wake, repeat=True, enabled=True, overwrite=True)
        for action in ("disable", "enable", "delete"):
            extra[f"alarm:{action}"] = method("manage_alarm", action, 1)
    elif remote.wake:
        for action in ("set", "cancel"):
            key = f"alarm:{action}"
            extra[key] = _alarm(remote.wake[0], repeat=product in _JEROME_REPEAT | {"P4RN"}, enabled=action == "set")
            if bed.app in _SMART:
                observe[key] = ("alarm_acknowledgement",)
            if bed.app == "richmat_classic_apps":
                observe[key] = ("alarm_capable", "alarm_acknowledged")
    if bed.app == _AVOCADO:
        extra["alarm:enable"] = method("manage_alarm", "enable", 1)
        extra["alarm:disable"] = method("manage_alarm", "disable", 1)
        for wake in _PLUS_WAKE:
            if wake != "tv":
                extra[f"alarm:set:{wake}"] = _alarm(wake, repeat=True, enabled=True)
        extra["alarm:delete"] = method("manage_alarm", "delete", 1)
        extra["alarm:reuse"] = _alarm("tv", repeat=True, enabled=True, reuse=True)
        extra["alarm:delete_and_refresh"] = method("manage_alarm", "delete_and_refresh", 1)
    if bed.lamp and bed.app in _SMART:
        # The last settings query reports the lamp on. A repeated ON must be silent.
        extra["light:already_on"] = method("lights_on")
    if bed.lamp and (color := _STRIP_COLORS.get(bed.app)):
        extra["strip:color"] = method("set_light_color", {"tuple": color})
    if bed.aroma:
        # V303/V339 exercise all three upper limits on the settings page.
        extra["aroma:set"] = method("set_aroma", {"tuple": [60, 60, 12]})
    if bed.app in _SMART:
        observe["button:smart_base_query"] = ("settings_flags",)
    observed = (
        ("clock_reply_seen", "light_reply_seen", "detection_reply_seen")
        if bed.app == _PURELY
        else ("motors",) if bed.app == _AVOCADO_2 else ()
    )
    if bed.split_feedback:
        observed = ("reports",)

    loss_after_ms = None
    if bed.app == _PURELY and product == "F0RM":
        observed += ("motor_angles",)
        loss_after_ms = 150
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:back_up"] = method("move_back_up")

    finite = None
    setup = None
    if bed.app == "smart_base" and product == "GVRM":
        # The Foot selection uses an empty legacy operand. Restore Head for
        # the catalog button. This layout has no paired up/down cover.
        setup = set_value("select", "smart_base_head_foot", "head")
        finite = FiniteProbe(press("smart_base_motor_1_2_up"), 1200, 400)
    return Recipe(
        bed,
        extra=extra,
        observe_after=observe,
        observe_after_notify=observed,
        finite=finite,
        lease_setup=setup,
        loss_after_ms=loss_after_ms,
        renew=None if finite else (1200, 800),
        stop_ms=None if finite else 1375,
    )
