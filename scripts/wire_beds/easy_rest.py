"""Easy Rest com.okin.easy_rest 1.1.1 (8), A30 E04–E14, RECHECK and Dec 5 Q1/Q2.

UART roles, frame fields and app gates come from those reports. Initial
revision, status, silence, CB25 travel and refresh tolerance, massage
transitions, readback values, link loss and reply timing are synthetic.
P1 preset keys have no proven receiver persistence. Only the CB25 routes
have a documented motor progress frame. CB37 returns after a lost link
without confirming release. That says nothing about physical movement.
"""

from dataclasses import dataclass
from datetime import datetime

from ..wire_calls import method, stop
from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_SOFTWARE = "00002a28-0000-1000-8000-00805f9b34fb"
_MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"

_DIRECTIONS = (
    (1, 0, 0),
    (-1, 0, 0),
    (0, 1, 0),
    (0, -1, 0),
    (1, 1, 0),
    (-1, -1, 0),
    (0, 0, 1),
    (0, 0, -1),
)
_FLATTEN = (-1, -1, -1)
_PRESETS = {0x1000, 0x2000, 0x4000, 0x8000, 0x10000}
_PRESET_PROBES = {
    "preset_zero_g": "zero_g",
    "preset_anti_snore": "anti_snore",
    "preset_tv": "tv",
    "preset_reading": "reading",
}
_CONFIG_QUERY = bytes.fromhex("2a000005810901ffff00002225124b")
_SOFTWARE_QUERY = bytes.fromhex("2a0000058200")
_CB37_ALARM_QUERY = bytes.fromhex("2a000003810100")
_WAKE = bytes.fromhex("5a0b00a5")
_DOT_MASSAGE = {0x800: "head", 0x400: "foot", 0x10000000: "mode", 0x200: "timer", 0x20000: "light"}
_DEFAULT_MASSAGE = {
    "5a0100000800a5": "head",
    "5a0100000400a5": "foot",
    "05021000000000": "mode",
    "05020000020000": "timer",
}
_STAR_MASSAGE = {"5a0103103066a5": "head", "5a0103103068a5": "foot", "5a0103103058a5": "mode"}


@dataclass
class _Alarm:
    repeat: int = 0
    wake: int = 0
    hour: int = 0
    minute: int = 0
    enabled: int = 0


class _Receiver:
    loss_deadline_ms = 193  # First refresh following an interrupted stream.

    def __init__(
        self, product: str, manufacturer: bytes | None, revision: bytes, silent: bool
    ) -> None:
        self.product = product
        self.manufacturer = manufacturer
        self.revision = revision
        self.cb25 = product in {"cb254202", "cb25", "f23", "j47", "kneading"}
        self.star = self.cb25 and manufacturer is not None and manufacturer.lower() == b"star"
        self.alarm_supported = product in {"dot", "cb254202", "cb25", "cb37"}
        self.subscribed = False
        self.awake = False
        self.clock_sent = False
        self.silent = silent
        # The quiet Dot supplies neither status nor a saved slot. The other
        # Dot starts with the retained fields of E14's known-settings vector.
        self.alarm = None if silent else _Alarm(1, 2, 6, 30, 1) if product == "dot" else _Alarm()
        self.light = False
        self.massage_seconds = 601
        self.head_massage, self.foot_massage = (1, 2) if self.cb25 else (3, 8)
        self.massage_mode = 3
        self.progress = [2500, 4000, 1500]
        self.active: bytes | None = None
        self.pending: tuple[bytes, ...] = ()
        self.lost_head_up = False
        self.tick = 0
        self.last_progress = -200

        if product == "cb37":
            self.stop = bytes.fromhex("aa0000010200")
            self.flat = bytes.fromhex("aa000001030109")
            self.moves = self._directions(
                "aa0000010104{:02x}000000",
                (1, 2, 4, 8, 64, 128),
                _DIRECTIONS[:4] + _DIRECTIONS[6:],
            )
        elif self.star or product == "elevate":
            self.stop = bytes.fromhex("5a010310300fa5")
            self.flat = bytes.fromhex(
                "5a0103103046a5" if product == "elevate" else "5a0103103010a5"
            )
            keys = (64, 65, 66, 67, 68, 69) if product == "elevate" else (0, 1, 2, 3, 12, 13, 8, 9)
            self.moves = self._directions("5a01031030{:02x}a5", keys, _DIRECTIONS[: len(keys)])
        else:
            self.stop = bytes.fromhex("05020000000000")
            self.flat = bytes.fromhex("05020800000000")
            self.moves = self._directions("0502000000{:02x}00", (1, 2, 4, 8, 5, 10, 64, 128))

    @staticmethod
    def _directions(
        pattern: str,
        keys: tuple[int, ...],
        vectors: tuple[tuple[int, int, int], ...] = _DIRECTIONS,
    ) -> dict[bytes, tuple[int, int, int]]:
        return {
            bytes.fromhex(pattern.format(key)): vector
            for key, vector in zip(keys, vectors, strict=True)
        }

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.active is not None or self.pending:
                raise ValueError("Easy Rest command ended without STOP or status query")
            self.clock_sent = False
        elif action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
        elif action == "read" and self.cb25 and self.subscribed:
            if uuid == _SOFTWARE:
                return self.revision
            if uuid == _MANUFACTURER and self.manufacturer is not None:
                return self.manufacturer
            raise ValueError("Unexpected Easy Rest information read")
        elif action == "write" and uuid == _WRITE and self.subscribed:
            self._write(data, now_ms, notify)
        elif action == "disconnect" or (action == "unsubscribe" and uuid == _NOTIFY):
            self.lost_head_up = self.active is not None and self.moves.get(self.active) == (1, 0, 0)
            self._advance(now_ms)
            self.subscribed = self.awake = self.clock_sent = False
            self.active, self.pending = None, ()
        else:
            raise ValueError(f"Unexpected Easy Rest GATT operation: {action} {uuid}")
        return b""

    def _advance(self, now_ms: int) -> None:
        if self.cb25 and self.active is not None:
            elapsed = min(now_ms - self.tick, 250)
            directions = _FLATTEN if self.active == self.flat else self.moves[self.active]
            for axis, direction in enumerate(directions):
                self.progress[axis] = min(10000, max(0, self.progress[axis] + direction * elapsed))

    def _progress(self, now_ms: int, notify: Notify) -> None:
        if self.cb25 and now_ms - self.last_progress >= 200:
            head, foot, lumbar = (value // 100 for value in self.progress)
            # The Q1 progress offsets are 4, 6, 8, 10, 5 and 7 in part order.
            notify(_NOTIFY, bytes((0xA5, 0x0D, 0, 0, head, 0, foot, 0, 0, 0, lumbar)))
            self.last_progress = now_ms

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.active is not None and data not in (self.active, self.stop):
            raise ValueError("Easy Rest command changed before STOP")
        if self.pending:
            if data != self.pending[0]:
                raise ValueError("Expected Easy Rest release sequence")
            self.pending = self.pending[1:]
        if data == _WAKE and (self.star or self.product == "elevate"):
            self.awake = True
            return
        if (self.star or self.product == "elevate") and not self.awake:
            raise ValueError("Easy Rest Star write before session wake")
        key = (
            int.from_bytes(data[2:6], "big")
            if len(data) == 7 and data[:2] == b"\x05\x02" and data[6] == 0
            else -1
        )
        if data == self.stop:
            if self.active is not None:
                self._advance(now_ms)
                self._progress(now_ms, notify)
            self.active = None
        elif data in self.moves or data == self.flat or (self.product == "dot" and key in _PRESETS):
            if self.active is not None and (
                now_ms - self.tick < 100
                or self.product == "cb37"
                or (data == self.flat and not self.cb25)
            ):
                raise ValueError("Easy Rest movement refreshed without the expected cadence")
            self._advance(now_ms)
            self.active, self.tick = data, now_ms
            self._progress(now_ms, notify)
        elif self._massage(data, key, notify) or self._clock(data) or self._alarm(data, notify):
            return
        elif self.product == "cb37" and data == _CONFIG_QUERY:
            # Retain the original synthetic configuration fixture in the Q2 layout.
            notify(_NOTIFY, bytes.fromhex("2a000005810003010b020102020000000000000000"))
        elif self.product == "cb37" and data == _SOFTWARE_QUERY:
            notify(_NOTIFY, bytes.fromhex("2a0000058200") + b"150".ljust(13))
        else:
            raise ValueError(f"No Easy Rest {self.product} command for {data.hex()}")

    def _massage(self, data: bytes, key: int, notify: Notify) -> bool:
        if not (self.cb25 or self.product == "dot"):
            return False
        query = b"\x5a\xb0\x00\xa5" if self.star else b"\x00\xb0"
        if data == query:
            if self.silent:
                return True
            report = bytearray(20 if self.cb25 else 16)
            report[:2] = b"\xa5\x0b"
            report[4:6] = self.massage_seconds.to_bytes(2, "big")
            report[6] = self.massage_mode
            if self.cb25:
                report[7] = self.foot_massage << 4 | self.head_massage
            else:
                report[7:9] = bytes((self.head_massage, self.foot_massage))
                report[13] = int(self.light)
            notify(_NOTIFY, bytes(report))
            return True
        if self.product == "dot":
            action = _DOT_MASSAGE.get(key)
        elif self.star and data[:4] == b"\x5a\xe0\x04\x07" and data[5:] == b"\0\0\xa5":
            expected = {1: 2, 2: 3, 3: 1}.get((self.massage_seconds + 599) // 600)
            if not (self.head_massage or self.foot_massage) or data[4] != expected:
                raise ValueError("Easy Rest Star timer disagrees with reported massage state")
            action = "timer"
        else:
            action = (_STAR_MASSAGE if self.star else _DEFAULT_MASSAGE).get(data.hex())
        if action is None:
            return False
        # Position Light releases after its query. CB25 massage releases before it.
        self.pending = (
            (self.stop, query)
            if self.cb25
            else (query, self.stop)
            if action == "light"
            else (query,)
        )
        if self.silent:
            return True
        if action == "light":
            self.light = not self.light
        elif action == "head":
            self.head_massage = (
                (self.head_massage + 1) % 4 if self.cb25 else (self.head_massage + 2) % 10
            )
        elif action == "foot":
            self.foot_massage = (
                (self.foot_massage + 1) % 4 if self.cb25 else (self.foot_massage + 2) % 10
            )
        elif action == "mode":
            self.massage_mode = (self.massage_mode + 1) % 4
        elif action == "timer":
            self.massage_seconds = (
                data[4] * 600
                if self.star
                else 600 * ((self.massage_seconds + 599) // 600 + 1) % 2400
            )
        return True

    def _clock(self, data: bytes) -> bool:
        offset = 4000 if self.cb25 else 2000
        sunday_zero = self.product == "dot"
        if self.product == "cb37":
            if not (len(data) == 14 and data[:6] == bytes.fromhex("aa0000030108")):
                return False
            fields = data[6:13]
            if not -12 <= int.from_bytes(data[-1:], signed=True) <= 14:
                raise ValueError("Invalid Easy Rest CB37 UTC offset")
        elif self.cb25:
            force_star = (
                self.product == "cb254202"
                and self.revision.isdigit()
                and 150 <= int(self.revision) <= 199
            )
            if self.star or not self.alarm_supported or force_star:
                if not (len(data) == 11 and data.startswith(b"\x5a\x14\x07") and data[-1] == 0xA5):
                    return False
                fields = data[3:-1]
            elif len(data) == 8 and data[0] == 7:
                fields = data[1:]
            else:
                return False
        elif sunday_zero and len(data) == 9 and data[:2] == b"\x07\x04":
            fields = data[2:]
        else:
            return False
        year, month, day, weekday, hour, minute, second = fields
        value = datetime(2000 + ((year + offset - 2000) % 256), month, day, hour, minute, second)
        if weekday != (value.isoweekday() % 7 if sunday_zero else value.isoweekday()):
            raise ValueError("Invalid Easy Rest clock weekday")
        self.clock_sent = True
        return True

    def _alarm(self, data: bytes, notify: Notify) -> bool:
        if not self.alarm_supported:
            return False
        is_cb37 = self.product == "cb37"
        query = _CB37_ALARM_QUERY if is_cb37 else b"\x5a\xc0\x00\xa5" if self.star else b"\x00\xc0"
        if data == query:
            alarm = self.alarm
            if alarm is None:
                return True
            if is_cb37:
                report = bytes.fromhex("2a000003810900") + bytes(
                    (alarm.repeat, 0, alarm.enabled, alarm.hour, alarm.minute, 0, 0, 0)
                )
            else:
                # Q1's ordinary alarm page consumes the slot-0 payload.
                report = (
                    bytes.fromhex("a50c0000")
                    + bytes((alarm.repeat, alarm.wake, alarm.hour, alarm.minute, 0, alarm.enabled))
                    + bytes(7)
                )
            notify(_NOTIFY, report)
            return True
        if (
            is_cb37
            and len(data) == 14
            and data[:7] == bytes.fromhex("aa000003020800")
            and data[-2:] == b"\0\0"
        ):
            repeat, wake, enabled, hour, minute = data[7:12]
            retained = (0, 9, 0, 0)
        elif (
            not is_cb37
            and len(data) == 9
            and data[:2] == b"\x07\x05"
            and data[6] == 0
            and data[8] == (0xA5 if self.cb25 else 0)
        ):
            repeat, wake, hour, minute = data[2:6]
            enabled = data[7]
            previous = self.alarm or _Alarm()
            retained = (previous.repeat, previous.wake, previous.hour, previous.minute)
        else:
            return False
        if enabled == 1:
            if (
                repeat != 0xFF
                or wake not in (1, 5, 8)
                or hour > 23
                or minute > 59
                or not (is_cb37 or self.clock_sent)
            ):
                raise ValueError("Invalid Easy Rest enabled alarm fields")
        elif enabled != 0 or (repeat, wake, hour, minute) != retained:
            raise ValueError("Invalid Easy Rest disabled alarm fields")
        self.alarm = _Alarm(repeat, wake, hour, minute, enabled)
        self.clock_sent = False
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_head_up
            and (
                (self.product == "dot" and not self.silent)
                or (self.product == "cb254202" and self.star)
            )
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped after Head up. The next sender tick has no live UART."
        if self.product == "dot":
            if (
                self.silent
                and not declared
                and name in {"lights_on", "lights_off"}
                and error == "ServiceValidationError"
                and detail
                == "The light's state is not known yet. Use the bed's remote or Toggle light once so the bed reports it, then try again."
            ):
                return "No light report arrived on this Dot. An absolute request cannot safely toggle an unknown light."
            return None
        if (
            not declared
            and name in {"memory_recall_1", "memory_program_1"}
            and error == "ValueError"
            and detail == "This memory slot is unavailable"
        ):
            return "This route never dispatches an Easy Rest preset slot."
        if error != "ServiceValidationError":
            return None
        prefix = "Contract Test Bed does not support "
        if declared and name == "lights_toggle" and detail == f"{prefix}lights.":
            if self.cb25:
                return "Easy Rest requires NormalLightFeature. This CB25 route only has RGBLightFeature."
            if self.product == "cb37":
                return "Easy Rest requires NormalLightFeature. CB37 Common only exposes RGB light."
            return "Star Elevate exposes motor controls and has no light feature."
        if declared:
            return None
        if (preset := _PRESET_PROBES.get(name)) and detail == f"{prefix}{preset}.":
            return "The Easy Rest preset page requires MemoryPositionFeature, absent on this route."
        if (
            name in {"massage_head_up", "massage_foot_up", "massage_mode_step"}
            and detail == f"{prefix}massage."
        ):
            if self.product == "cb37":
                return "CB37 Common implements NormalMassageFeature. The page requires BasicMassageFeature."
            if self.product == "elevate":
                return "Star Elevate has neither massage interface."
        if (
            self.product == "elevate"
            and name in {"lumbar_up", "lumbar_down"}
            and detail == f"{prefix}{name}."
        ):
            return "Star Elevate's motor handler has no mapping for part 8 (lumbar)."
        if name == "sync_clock" and detail == f"{prefix}sync_clock.":
            if self.product == "elevate":
                return "Star Elevate provides no clock command."
            if not self.alarm_supported:
                return "This route sends its clock at startup. The Easy Rest clock action requires AlarmFeature."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "easy_rest" or route.variant not in (None, "auto"):
        return None
    services = route.layout.get("services", {})
    roles = services.get(_SERVICE, ())
    properties = route.layout.get("properties", {})
    default = properties.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    if (
        roles.count(_WRITE) != 1
        or roles.count(_NOTIFY) != 1
        or "write-without-response" not in properties.get(_WRITE, default)
        or not {"notify", "indicate"}.intersection(properties.get(_NOTIFY, default))
    ):
        return None
    name = str(route.entry_data.get("ble_device_name", "")).upper()
    match name:
        case _ if name.startswith("STAR254257"):
            product = "j47"
        case _ if name.startswith(("STAR254205", "STAR255401", "STAR254203")):
            product = "f23"
        case _ if name.startswith(("STAR254201", "STAR254202")):
            product = "cb254202"
        case _ if name.startswith(("STAR255402", "STAR255403")):
            product = "kneading"
        case _ if name.startswith("STAR25"):
            product = "cb25"
        case _ if name.startswith("ELEVATE"):
            product = "elevate"
        case _ if name.startswith("SMARTBED"):
            suffix = name[8:]
            if (
                (suffix.startswith("7") and not suffix.startswith(("7404", "7405")))
                or suffix.startswith(("94", "A2", "E4"))
                or (suffix[:1] in {"B", "C", "D"} and suffix[1:2] in {"1", "2", "4", "6"})
            ):
                product = "cb37"
            elif suffix[:1] in {"0", "1", "2", "4", "5", "8"}:
                product = "dot"
            else:
                return None
        case _:
            return None
    options = route.receiver_options
    if set(options) - {"manufacturer", "revision", "silent_status"}:
        raise ValueError("Unknown Easy Rest receiver option")
    silent = options.get("silent_status", False)
    if not isinstance(silent, bool) or (silent and product != "dot"):
        raise ValueError("Only Dot supports the silent Easy Rest status probe")
    info = services.get(_INFO, ())
    maker = str(options.get("manufacturer", "")).encode("ascii") if _MANUFACTURER in info else None
    receiver = _Receiver(product, maker, str(options.get("revision", "")).encode("ascii"), silent)
    if receiver.cb25:
        if info.count(_SOFTWARE) != 1 or "read" not in properties.get(_SOFTWARE, default):
            return None
        if maker is not None and (
            info.count(_MANUFACTURER) != 1 or "read" not in properties.get(_MANUFACTURER, default)
        ):
            return None
    extra = {"release:before_tick": stop(method("hold_control", "head_up", 5000), True, 0.050)}
    alarms = {"enable": "memory_1", "disable": "none"}
    if product == "dot":
        alarms = {"disable_initial": "none", **alarms}
        if not silent:
            extra["light:on_after_off"] = method("lights_on")
            alarms.update(zero_g="zero_g", massage="massage")
    for label, wake in alarms.items() if receiver.alarm_supported else ():
        extra[f"alarm:{label}"] = method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": wake != "none",
                    "hour": 6,
                    "minute": 30,
                    "weekdays": [],
                    "wake_action": wake,
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        )
    loss = (
        (product == "dot" and not silent)
        or (product == "cb254202" and receiver.star)
        or product == "cb37"
    )
    if loss:
        extra["fault:link_loss"] = method("hold_control", "head_up", 1000)
        extra["after_reconnect:foot_down"] = method("move_feet_down")
        extra["after_reconnect:status"] = method("async_refresh_diagnostics")
    return Recipe(
        receiver,
        lease_control="head_up",
        renew=(1250, 750),
        extra=extra,
        observe_after_notify=("motor_progress",) if receiver.cb25 else (),
        observe_after={"async_refresh_diagnostics": ("configuration_pages", "software_version")}
        if product == "cb37"
        else {},
        loss_after_ms=155 if loss else None,
    )
