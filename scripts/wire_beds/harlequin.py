"""Harlequin (com.okin.oai 0.0.12), V01–V61 and the two December 5 addenda.

The Nordic UART receiver accepts one of the two app dialects. The split
drivers change the side and, for XiaoBao, the frame length and field order.
Only documented queries produce input. No position report or
write ACK is assumed. Initial values, reserved report bytes,
massage cycles, timer changes, retention across link loss and immediate replies
are synthetic.
"""

from dataclasses import dataclass
from datetime import datetime

from scripts.wire_calls import Description, method, press, set_value, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_LEGACY = {"okin24", "okin24_split"}
_SLEEP = {"xiaobao", "xiaobao_single", "xiaobao_split"}
_DIRECTIONS = (1, 2, 4, 8)
_LEGACY_PRESETS = (0x1000, 0x2000, 0x4000, 0x8000, 0x10000, 0x40000, 0x08000000, 0x80000000)
_SLEEP_PRESETS = (
    {bytes((1, 3, 1, key)) for key in (1, 2, 3, 4, 5, 6, 9)}
    | {bytes((1, 5, 1, key)) for key in range(0x21, 0x27)}
    | {bytes.fromhex("0901080000008000000000")}
)
_MFP = bytes.fromhex("2a000005810900ffff00002225124b")
_SETTINGS = bytes.fromhex("2a0000078100")
_MASSAGE = bytes.fromhex("2a000002810103")
_MASSAGE_REPORT = bytes.fromhex("2a000002810103")
# Level 0 of each control, and the levels the app sends.
_LEVEL_CODES = (
    ("timer", 0x48, range(1, 4)),
    ("mode", 0x41, range(1, 5)),
    ("head", 0x4F, range(4)),
    ("foot", 0x53, range(5)),
)


@dataclass(frozen=True)
class _Alarm:
    days: int = 0
    wake: int = 0
    hour: int = 0
    minute: int = 0
    flag: int = 0


@dataclass
class _Massage:
    mode: int
    intensity: int
    ticks: int

    def report(self) -> bytes:
        return bytes([self.mode << 4 | self.intensity]) + self.ticks.to_bytes(2, "little")


class Harlequin:
    loss_write_count = 2
    loss_deadline_ms = 600

    def __init__(self, variant: str, part: int) -> None:
        self.sleep = variant in _SLEEP
        self.split = variant.endswith("_split")
        self.single = variant == "xiaobao_single"
        self.sides = (1, 2) if self.split else (0,)
        self.subscribed = self.calibrated = False
        self.held: bytes | None = None
        self.release: bytes | None = None
        self.last_press_ms = 0
        self.lost: bytes | None = None
        # Okin 24 has one alarm. The split receiver reports both of its alarms at once.
        self.alarms = {0: _Alarm(flag=int(not self.split)), 1: _Alarm(), 2: _Alarm()}
        self.reported: set[tuple[int, _Alarm]] = set()
        self.massage = {1: _Massage(2, 3, 600), 2: _Massage(3, 2, 0)}
        # Without sides the bed keeps one mode and timer, and a level per zone.
        self.levels = {"timer": 1, "mode": 2, "head": 1, "foot": 2}
        self.part = part
        self.left = self.right = self.strength = 1
        self.mode = self.pwm = 0

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("Wrong Harlequin service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost = self.held
            self.held = self.release = None
            self.subscribed = self.calibrated = False
        elif action == "subscribe" and uuid == _RX:
            self.subscribed = True
        elif not self.subscribed:
            raise ValueError("Harlequin requires a subscription on the current link")
        elif action == "before":
            if self.held is not None:
                raise ValueError("Missing release before next Harlequin command")
            self.calibrated = False
        elif action != "write" or uuid != _TX:
            raise ValueError("Unexpected Harlequin operation")
        elif self.held is not None:
            if data == self.release:
                self.held = self.release = None
            elif data != self.held:
                raise ValueError("Expected the same side and key or its neutral release")
            elif now_ms - self.last_press_ms != 300:
                raise ValueError("Expected a 300 ms refresh")
        elif self.sleep:
            self._xiaobao(data, notify)
        else:
            self._okin(data, notify)
        if action == "write" and self.held is not None:
            self.last_press_ms = now_ms
        return b""

    def _clock(self, fields: bytes) -> None:
        if self.sleep:
            if len(fields) != 8 or not -12 <= int.from_bytes(fields[7:], signed=True) <= 14:
                raise ValueError("Invalid XiaoBao clock offset")
            fields = fields[:7]
        year, month, day, weekday, hour, minute, second = fields
        stamp = datetime(2000 + year, month + int(not self.sleep and not self.split), day, hour, minute, second)
        if stamp.isoweekday() != weekday:
            raise ValueError("Wrong local weekday")
        self.calibrated = True

    def _enable(self, side: int, alarm: _Alarm) -> None:
        if (
            not self.calibrated
            # Bit 7 repeats the chosen days. Without it one day is set, once.
            or (alarm.days <= 0x80 and alarm.days not in (1, 2, 4, 8, 16, 32, 64))
            or alarm.wake not in (1, 5, 6, 8, 9)
            or alarm.hour >= 24
            or alarm.minute >= 60
        ):
            raise ValueError("Invalid or uncalibrated alarm")
        expected_flag = self.alarms[side].flag
        if self.split and self.sleep:
            peer = self.alarms[3 - side]
            if peer.days and (peer.hour, peer.minute) == (alarm.hour, alarm.minute):
                raise ValueError("Conflicting split alarm write")
            expected_flag = int(not expected_flag)
        if alarm.flag != expected_flag:
            raise ValueError("Alarm flag does not follow the report")
        self.alarms[side] = alarm
        self.calibrated = False

    def _okin(self, data: bytes, notify: Notify) -> None:
        if data == b"\x00\xb0":
            return
        if data == b"\x00\xc0":
            alarms = [self.alarms[side] for side in self.sides]
            notify(_RX, b"\xa5\x0c\0\0" + b"".join(
                bytes((a.days, a.wake, a.hour, a.minute, 0, bool(a.days), a.flag)) for a in alarms
            ))
        elif data.startswith(b"\x07\x04"):
            self._clock(data[2:])
        elif data.startswith(b"\x07\x05"):
            days, wake, hour, minute, reserved, enable, side, flag = data[2:]
            if side not in (self.sides if self.split else (enable,)) or reserved:
                raise ValueError("Invalid legacy alarm fields")
            if enable == 1:
                self._enable(side if self.split else 0, _Alarm(days, wake, hour, minute, flag))
            elif not any((flag, wake, hour, minute, enable, days)):
                self.alarms[side if self.split else 0] = _Alarm()
            else:
                raise ValueError("Invalid legacy alarm close")
        elif len(data) == 7 and data[:2] == b"\x05\x02" and data[6] in self.sides:
            key = int.from_bytes(data[2:6])
            if key in _DIRECTIONS or key in _LEGACY_PRESETS:
                self.held = data
                self.release = bytes((5, 2, 0, 0, 0, 0, data[6]))
            elif key in (0x800, 0x400):
                if self.split and data[6] != (1 if key == 0x800 else 2):
                    raise ValueError("Wrong side for legacy massage intensity")
            elif key not in (0, 3, 0x100, 0x200, 0x10000000):
                raise ValueError("Unknown legacy key")
        else:
            raise ValueError(f"Unexpected Okin 24 frame {data.hex()}")

    def _xiaobao(self, data: bytes, notify: Notify) -> None:
        if data == _MFP:
            notify(_RX, bytes.fromhex("2a000005810e00010000010001"))
        elif data == _SETTINGS:
            levels = self.right << 4 | self.left
            state = bytes((self.mode, 0, self.strength, self.pwm, 0, 0, 0, levels, self.part))
            notify(_RX, bytes.fromhex("2a0000078109") + state)
        elif data == _MASSAGE:
            if self.split:
                notify(
                    _RX,
                    bytes.fromhex("2a000002810103")
                    + self.massage[1].report()
                    + self.massage[2].report(),
                )
            else:
                notify(_RX, _MASSAGE_REPORT + self._zone("head") + self._zone("foot"))
        elif data.startswith(bytes.fromhex("aa000007")):
            self._settings(data[4:])
        elif data.startswith(bytes.fromhex("aa0000030108")):
            self._clock(data[6:])
        elif len(data) >= 4 and data[1] in self.sides and data[2] == 0:
            side = data[1]
            if data[0] == 0x2A and data[3:] == bytes.fromhex("03810101"):
                a = self.alarms[side]
                header = bytes((0x2A, side, 0, 3, 0x81, 8, 1))
                notify(_RX, header + bytes((a.days, a.wake, bool(a.days), a.hour, a.minute, a.flag)))
                self.reported.add((side, a))
            elif data[0] == 0xAA:
                self._command(side, data)
            else:
                raise ValueError("Unknown XiaoBao query")
        else:
            raise ValueError(f"Unexpected XiaoBao frame {data.hex()}")

    def _command(self, side: int, data: bytes) -> None:
        body = data[3:]
        if body.startswith(b"\x01\x01\x04"):
            suffix = bytes(2 if self.split else 3)
            if len(body) < 4 or body[3] not in (0, *_DIRECTIONS) or body[4:] != suffix:
                raise ValueError("Invalid XiaoBao movement")
            if body[3]:
                self.held, self.release = data, data[:6] + b"\x00" + suffix
        elif body == b"\x01\x02\x00":
            if self.mode == 2:
                self.mode = 0
        elif body in _SLEEP_PRESETS:
            return
        elif body.startswith(b"\x03\x02\x08\x01"):
            if body[4:] == bytes(7):
                self.alarms[side] = _Alarm()
                return
            days, wake, enable, hour, minute, reserved, flag = body[4:]
            if enable != 1 or reserved:
                raise ValueError("Invalid XiaoBao alarm fields")
            self._enable(side, _Alarm(days, wake, hour, minute, flag))
        elif body.startswith(b"\x02"):
            self._massage(side, body[1:])
        else:
            raise ValueError(f"Unknown XiaoBao key {body.hex()}")

    def _massage(self, side: int, payload: bytes) -> None:
        if len(payload) == 3 and payload[:2] == b"\x01\x01":
            if payload[2] in (0x40, 0x41):
                if self.split:
                    self.massage[side].ticks = 1200 if payload[2] == 0x40 else 0
                else:
                    self.levels["timer"] = 2 if payload[2] == 0x40 else 0
                return
            if not self.split:
                self._level(payload[2])
                return
        if (
            not self.split
            or len(payload) != 5
            or payload[:3] != bytes((5, 3, side))
            or payload[4] != 1
        ):
            raise ValueError("Invalid XiaoBao massage frame")
        group = self.massage[side]
        if payload[3] == 1:
            group.intensity = (group.intensity + 1) % 4
        elif payload[3] == 2:
            group.ticks += 600
        elif payload[3] == 3:
            group.mode = (group.mode + 1) % 4
        else:
            raise ValueError("Unknown massage cycle")

    def _zone(self, zone: str) -> bytes:
        level, timer = self.levels[zone], self.levels["timer"]
        raw = self.levels["mode"] << 4 | (3 * level - 2 if level else 0)
        return bytes([raw]) + (600 * timer - 300 if timer else 0).to_bytes(2, "little")

    def _level(self, code: int) -> None:
        # Head 4 and foot off share a code. Take the one that is a step from here.
        if code == 0x53 and self.levels["head"] == 3:
            self.levels["head"] = 4
            return
        for control, base, levels in _LEVEL_CODES:
            if code - base in levels:
                self.levels[control] = code - base
                return
        raise ValueError(f"Unknown massage level {code:02x}")

    def _settings(self, body: bytes) -> None:
        if body.startswith(b"\x04\x03"):
            part, left, right = body[2:]
            if (
                part != self.part
                or left not in (1, 2, 3)
                or right not in (1, 2, 3)
                or (self.single and right != self.right)
                or (left != self.left and right != self.right)
            ):
                raise ValueError("Invalid sensitivity or lost peer setting")
            self.left, self.right = left, right
        elif body == bytes.fromhex("01080002010100000000"):
            self.mode, self.strength, self.pwm = 0, 1, 0
        elif body.startswith(b"\x01\x08"):
            mode, fixed_2, strength, fixed_1, pwm, timer, pad1, pad2 = body[2:]
            if (
                mode not in (1, 2)
                or (fixed_2, fixed_1, timer, pad1, pad2) != (2, 1, 10, 0, 0)
                or not (
                    strength == 4
                    and 25 <= pwm <= 80
                    or (strength, pwm) in ((1, 30), (2, 50), (3, 70))
                )
            ):
                raise ValueError("Invalid slow anti-snore setting")
            self.mode, self.strength, self.pwm = mode, strength, pwm
        else:
            raise ValueError("Unknown XiaoBao setting")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if (
                self.split
                and name == "fault:link_loss"
                and self.lost
                == bytes.fromhex("aa0200010104080000" if self.sleep else "05020000000802")
                and error == "BedNotConnectedError"
                and detail
                == "The bed is not connected. Check that it is powered on and in range, then try again."
            ):
                return "The right foot was moving when the original subscription was lost."
            if (
                self.sleep
                and self.split
                and name == "alarm:conflict"
                and (1, _Alarm(0xFF, 1, 7, 30, 1)) in self.reported
                and error == "ServiceValidationError"
                and detail
                == "The other side already has an alarm at that time. Choose a different time."
            ):
                return "The left alarm already occupies 07:30."
            return None
        if error != "ServiceValidationError":
            return None
        if (
            not self.sleep
            and name in ("memory_program_1", "memory_program_2")
            and detail == "Contract Test Bed does not support memory programming."
        ):
            return "Legacy model memory tiles recall only."
        if (
            self.sleep
            and name == "massage_toggle"
            and detail == "Contract Test Bed does not support massage toggle."
        ):
            return "XiaoBao uses separate On and Off keys."
        if (
            self.split
            and self.sleep
            and name in ("massage_head_up", "massage_foot_up")
            and detail == "Contract Test Bed does not support massage."
        ):
            return "The split massage page has one intensity key for the selected side."
        return None


def _alarm(
    hour: int, minute: int, wake: str, *, enabled: bool = True, once: bool = False
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "wake_action": wake,
                "confirm_custom_position": wake == "memory_1",
                "weekdays": [] if once else list(range(7)),
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    reports = {"notify", "indicate"}
    part = route.receiver_options.get("part", 3)
    if (
        route.bed_type != "harlequin"
        or route.variant not in _LEGACY | _SLEEP
        or chars.count(_TX) != 1
        or chars.count(_RX) != 1
        or "write-without-response"
        not in props.get(_TX, props.get("*", ["write-without-response"]))
        or not reports.intersection(props.get(_RX, props.get("*", reports)))
        or (
            route.receiver_options
            and (
                route.variant not in _SLEEP
                or set(route.receiver_options) != {"part"}
                or type(part) is not int
                or part not in (1, 2, 3)
            )
        )
    ):
        return None
    bed = Harlequin(route.variant, part)
    extra: dict[str, Description] = {}
    observe = {}
    if bed.sleep and bed.split:
        extra["massage:right_cycles"] = steps(
            press("harlequin_massage_intensity"),
            press("harlequin_massage_timer"),
            method("massage_mode_step"),
        )
        observe["massage:right_cycles"] = ("split_massage",)
        extra["side:left"] = set_value("select", "harlequin_side", "left")
        extra["massage:left_on"] = set_value("switch", "harlequin_massage", True)
        extra["massage:left_off"] = set_value("switch", "harlequin_massage", False)
        extra["alarm:left"] = _alarm(7, 30, "zero_g")
        extra["side:right"] = set_value("select", "harlequin_side", "right")
        extra["alarm:conflict"] = _alarm(7, 30, "zero_g")
    else:
        extra["set_alarm:True"] = _alarm(6, 45, "memory_1")
        extra["set_alarm:False"] = _alarm(6, 45, "memory_1", enabled=False)
    extra["alarm:once"] = _alarm(3, 0, "flat", once=True)
    if bed.split:
        if bed.sleep:
            extra["memory:save_right"] = method("program_memory", 2)
        extra["memory:recall_right"] = method("preset_memory", 2)
        extra["fault:link_loss"] = method("hold_control", "foot_down", 1000)
        extra["after_reconnect:hold"] = method("hold_control", "head_down", 450)
        extra["after_reconnect:refresh"] = method("async_refresh_diagnostics")
        if bed.sleep:
            extra["after_reconnect:clear_left"] = steps(
                set_value("select", "harlequin_side", "left"),
                _alarm(7, 30, "zero_g", enabled=False),
            )
    if bed.sleep:
        # Startup discovery adds Custom after High in the generic selector sweep.
        # Exercise the slider's upper limit and retain the original High writes.
        extra["anti_snore:custom_max"] = set_value("switch", "harlequin_anti_snore", True)
        extra["anti_snore:high"] = steps(
            set_value("switch", "harlequin_anti_snore", False),
            set_value("select", "harlequin_anti_snore_strength", "high"),
            set_value("switch", "harlequin_anti_snore", True),
            set_value("switch", "harlequin_anti_snore", False),
        )
        extra["anti_snore:high_demo"] = steps(
            set_value("switch", "harlequin_anti_snore_demo", True),
            set_value("switch", "harlequin_anti_snore_demo", False),
        )
    return Recipe(
        bed,
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=450 if bed.split else None,
        extra=extra,
        observe_after=observe,
    )
