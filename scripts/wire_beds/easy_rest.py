"""Easy Rest com.okin.easy_rest 1.1.1 (8), E07–E14, RECHECK and Dec 5 Q1/Q2.

UART roles, frame fields and app gates come from those reports. Initial
revision and status, motion speed, massage transitions, refresh tolerance,
readback values and notification timing are synthetic. P1 preset keys have
no proven receiver persistence. CB37 has no proven percentage reply here.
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

_DIRECTIONS = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0),
               (1, 1, 0), (-1, -1, 0), (0, 0, 1), (0, 0, -1))
_STOPPED = (0, 0, 0)
_FLATTEN = (-1, -1, -1)
_PRESETS = {0x1000, 0x2000, 0x4000, 0x8000, 0x10000}
_PRESET_PROBES = {
    "preset_zero_g": "zero_g", "preset_anti_snore": "anti_snore",
    "preset_tv": "tv", "preset_reading": "reading",
}
_CONFIG_QUERY = bytes.fromhex("2a000005810901ffff00002225124b")
_SOFTWARE_QUERY = bytes.fromhex("2a0000058200")
_CB37_ALARM_QUERY = bytes.fromhex("2a000003810100")
_WAKE = bytes.fromhex("5a0b00a5")


@dataclass
class _Alarm:
    repeat: int = 0
    wake: int = 0
    hour: int = 0
    minute: int = 0
    enabled: int = 0


class _Receiver:
    def __init__(self, product: str, manufacturer: bytes, revision: bytes) -> None:
        self.product = product
        self.manufacturer = manufacturer
        self.revision = revision
        self.cb25 = product in {"cb254202", "cb25", "f23", "j47", "kneading"}
        self.star = self.cb25 and manufacturer.lower() == b"star"
        self.alarm_supported = product in {"dot", "cb254202", "cb25", "cb37"}
        self.subscribed = False
        self.awake = False
        self.clock: datetime | None = None
        self.alarm = _Alarm()
        self.light = False
        self.massage_seconds = 900
        self.head_massage = 1
        self.foot_massage = 2
        self.massage_mode = 1
        self.progress = [25.0, 40.0, 15.0]
        self.active: bytes | None = None
        self.motion = _STOPPED
        self.tick = 0
        self.at = 0
        self.last_progress = 0

        if product == "cb37":
            self.stop = bytes.fromhex("aa0000010200")
            self.flat = bytes.fromhex("aa000001030109")
            self.moves = self._directions(
                "aa0000010104{:02x}000000", (1, 2, 4, 8, 64, 128),
                _DIRECTIONS[:4] + _DIRECTIONS[6:],
            )
        elif self.star or product == "elevate":
            self.stop = bytes.fromhex("5a010310300fa5")
            self.flat = bytes.fromhex("5a0103103046a5" if product == "elevate" else "5a0103103010a5")
            keys = (64, 65, 66, 67, 68, 69) if product == "elevate" else (0, 1, 2, 3, 12, 13, 8, 9)
            self.moves = self._directions("5a01031030{:02x}a5", keys, _DIRECTIONS[:len(keys)])
        else:
            self.stop = bytes.fromhex("05020000000000")
            self.flat = bytes.fromhex("05020800000000")
            self.moves = self._directions("0502000000{:02x}00", (1, 2, 4, 8, 5, 10, 64, 128))

    @staticmethod
    def _directions(
        pattern: str, keys: tuple[int, ...], vectors: tuple[tuple[int, int, int], ...] = _DIRECTIONS,
    ) -> dict[bytes, tuple[int, int, int]]:
        return {bytes.fromhex(pattern.format(key)): vector for key, vector in zip(keys, vectors, strict=True)}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self._advance(now_ms)
        if action == "before":
            if self.active is not None:
                raise ValueError("Easy Rest motion crossed a command boundary without STOP")
        elif action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
        elif action == "read" and self.cb25 and self.subscribed and uuid in (_SOFTWARE, _MANUFACTURER):
            return self.revision if uuid == _SOFTWARE else self.manufacturer
        elif action == "write" and uuid == _WRITE and self.subscribed:
            self._write(data, now_ms, notify)
        elif action == "disconnect" or (action == "unsubscribe" and uuid == _NOTIFY):
            self.subscribed = self.awake = False
            self.active, self.motion = None, _STOPPED
        else:
            raise ValueError(f"Unexpected Easy Rest GATT operation: {action} {uuid}")
        return b""

    def _advance(self, now_ms: int) -> None:
        # Limit streamed travel if a refresh stalls. A CB37 key stays latched.
        end = min(now_ms, self.tick + 250) if self.product != "cb37" else now_ms
        elapsed = max(0, end - self.at)
        for axis, direction in enumerate(self.motion):
            self.progress[axis] = min(100, max(0, self.progress[axis] + direction * elapsed / 40))
        self.at = now_ms

    def _progress(self, now_ms: int, notify: Notify) -> None:
        if self.cb25 and now_ms - self.last_progress >= 200:
            head, foot, lumbar = map(int, self.progress)
            # The Q1 progress offsets are 4, 6, 8, 10, 5 and 7 in part order.
            notify(_NOTIFY, bytes((0xA5, 0x0D, 0, 0, head, 0, foot, 0, 0, 0, lumbar)))
            self.last_progress = now_ms

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == _WAKE and (self.star or self.product == "elevate"):
            self.awake = True
            return
        if (self.star or self.product == "elevate") and not self.awake:
            raise ValueError("Easy Rest Star write before session wake")
        key = int.from_bytes(data[2:6], "big") if len(data) == 7 and data[:2] == b"\x05\x02" and data[6] == 0 else -1
        if data == self.stop:
            if self.active is not None:
                self._progress(now_ms, notify)
            self.active, self.motion = None, _STOPPED
        elif data in self.moves or data == self.flat or (self.product == "dot" and key in _PRESETS):
            if self.active is not None and (
                self.active != data or now_ms - self.tick < 100
                or (self.product == "cb37" and data in self.moves)
            ):
                raise ValueError("Easy Rest movement changed or refreshed without the expected cadence")
            self.active, self.tick = data, now_ms
            self.motion = _FLATTEN if data == self.flat else self.moves.get(data, _STOPPED)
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
        if data == (b"\x5a\xb0\x00\xa5" if self.star else b"\x00\xb0"):
            report = bytearray(20)
            report[:2] = b"\xa5\x0b"
            report[4:6] = self.massage_seconds.to_bytes(2, "big")
            report[6] = self.massage_mode
            if self.cb25:
                report[7] = self.foot_massage << 4 | self.head_massage
            else:
                report[7:9] = bytes((2 * self.head_massage, 2 * self.foot_massage))
                report[13] = int(self.light)
            notify(_NOTIFY, bytes(report))
        elif self.product == "dot" and key == 0x20000:
            self.light = not self.light
        elif (self.star and data == bytes.fromhex("5a0103103066a5")) or (
            self.cb25 and not self.star and data == bytes.fromhex("5a0100000800a5")
        ) or (self.product == "dot" and key == 0x800):
            self.head_massage = (self.head_massage + 1) % 4
        elif (self.star and data == bytes.fromhex("5a0103103068a5")) or (
            self.cb25 and not self.star and data == bytes.fromhex("5a0100000400a5")
        ) or (self.product == "dot" and key == 0x400):
            self.foot_massage = (self.foot_massage + 1) % 4
        elif (self.star and data == bytes.fromhex("5a0103103058a5")) or (not self.star and key == 0x10000000):
            self.massage_mode = (self.massage_mode + 1) % 4
        elif not self.star and key == 0x200:
            self.massage_seconds = 600 * (self.massage_seconds // 600 + 1) % 2400
        elif self.star and data[:4] == b"\x5a\xe0\x04\x07" and data[5:] == b"\0\0\xa5":
            expected = {1: 2, 2: 3, 3: 1}.get((self.massage_seconds + 599) // 600)
            if not (self.head_massage or self.foot_massage) or data[4] != expected:
                raise ValueError("Easy Rest Star timer disagrees with reported massage state")
            self.massage_seconds = data[4] * 600
        else:
            return False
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
            force_star = self.product == "cb254202" and self.revision.isdigit() and 150 <= int(self.revision) <= 199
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
        self.clock = value
        return True

    def _alarm(self, data: bytes, notify: Notify) -> bool:
        if not self.alarm_supported:
            return False
        is_cb37 = self.product == "cb37"
        query = _CB37_ALARM_QUERY if is_cb37 else b"\x5a\xc0\x00\xa5" if self.star else b"\x00\xc0"
        if data == query:
            alarm = self.alarm
            if is_cb37:
                report = bytes((0x2A, 0, 0, 3, 0x81, 9, 0, alarm.repeat, 0, alarm.enabled,
                                alarm.hour, alarm.minute, 0, 0, 0))
            else:
                # Q1 describes both layouts, but does not pin which length the receiver returns.
                # This exchange exercises the ordinary alarm page's slot-0 payload.
                report = bytes((0xA5, 0x0C, 0, 0, alarm.repeat, alarm.wake, alarm.hour,
                                alarm.minute, 0, alarm.enabled)) + bytes(7)
            notify(_NOTIFY, report)
            return True
        if is_cb37 and len(data) == 14 and data[:7] == bytes.fromhex("aa000003020800") and data[-2:] == b"\0\0":
            repeat, wake, enabled, hour, minute = data[7:12]
            retained = (0, 9, 0, 0)
        elif not is_cb37 and len(data) == 9 and data[:2] == b"\x07\x05" and data[6] == 0 and data[8] == (0xA5 if self.cb25 else 0):
            repeat, wake, hour, minute = data[2:6]
            enabled = data[7]
            retained = (self.alarm.repeat, self.alarm.wake, self.alarm.hour, self.alarm.minute)
        else:
            return False
        if enabled == 1:
            if repeat != 0xFF or wake not in (1, 5, 8) or hour > 23 or minute > 59 or self.clock is None:
                raise ValueError("Invalid Easy Rest enabled alarm fields")
        elif enabled != 0 or (repeat, wake, hour, minute) != retained:
            raise ValueError("Invalid Easy Rest disabled alarm fields")
        self.alarm = _Alarm(repeat, wake, hour, minute, enabled)
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.product == "dot":
            return None
        if (not declared and name in {"memory_recall_1", "memory_program_1"}
                and error == "ValueError" and detail == "This memory slot is unavailable"):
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
        if name in {"massage_head_up", "massage_foot_up", "massage_mode_step"} and detail == f"{prefix}massage.":
            if self.product == "cb37":
                return "CB37 Common implements NormalMassageFeature. The page requires BasicMassageFeature."
            if self.product == "elevate":
                return "Star Elevate has neither massage interface."
        if self.product == "elevate" and name in {"lumbar_up", "lumbar_down"} and detail == f"{prefix}{name}.":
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
    if (_WRITE not in roles or _NOTIFY not in roles or
            "write-without-response" not in properties.get(_WRITE, ()) or
            not {"notify", "indicate"}.intersection(properties.get(_NOTIFY, ()))):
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
    if set(options) - {"manufacturer", "revision"}:
        raise ValueError("Unknown Easy Rest receiver option")
    receiver = _Receiver(product, str(options.get("manufacturer", "")).encode("ascii"),
                         str(options.get("revision", "")).encode("ascii"))
    if receiver.cb25 and _SOFTWARE not in services.get(_INFO, ()):
        return None
    extra = {"release:before_tick": stop(method("hold_control", "head_up", 5000), True, 0.050)}
    if product == "dot":
        extra["light:on_after_off"] = method("lights_on")
    for enabled in (True, False) if receiver.alarm_supported else ():
        extra[f"alarm:{'enable' if enabled else 'disable'}"] = method("configure_alarm", {"alarm": {
            "enabled": enabled, "hour": 6, "minute": 35, "weekdays": [],
            "wake_action": "memory_1" if enabled else "none",
            "reference_time": "local_start", "record_identity": None,
        }})
    return Recipe(
        receiver, lease_control="head_up", renew=(1250, 750), extra=extra,
        observe_after={"lease:expire": ("motor_progress",), "lease:stop": ("motor_progress",)}
        if receiver.cb25 else {},
    )
