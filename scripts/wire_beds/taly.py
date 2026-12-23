"""TALY SLEEP 0.2.84 (2084), ordinary bed, hub, air and temperature panels.

A75's corrected callback tables describe FFE1 packets, not measured device
responses. Slot contents, starting values, travel rate, sampling and reply
latency are synthetic. Callbacks arrive whole and the app ignores their
trailers. Only outbound FFE3 frames are chunked and checksummed here.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe3-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe1-0000-1000-8000-00805f9b34fb"
_BROADCAST = bytes.fromhex("ffffffff")
# Exact name, password-check header and chamber count on the sampled routes.
_ROUTES = {
    "bedstead": (r"TL-B-[0-9A-F]{8}", "01002b140f", 0),
    "hub-a3": (r"TL-Q-3-F13[0-9A-F]{5}", "fd14020600", 3),
    "airbag-a3": (r"TL-A-3-A13[0-9A-F]{5}", "ff14021100", 3),
    "airbag-a6": (r"TL-A-6-A16[0-9A-F]{5}", "ff14021100", 6),
    "airbag-a12": (r"TL-A-12-A01[0-9A-F]{5}", "ff14021100", 12),
    "sealy-trial": (r"TL-A-A01[0-9A-F]{5}", "ff14021100", 12),
    "mono-v1": (r"TL-W-B01[0-9A-F]{5}", "fe14000b00", 0),
    "mono-v2": (r"C1-1-B01[0-9A-F]{5}", "fe14000b00", 0),
    "stereo-v2": (r"C1-2-B02[0-9A-F]{5}", "fe14000b00", 0),
}
_SLOTS = (
    (0x01, bytes.fromhex("a1234567")),  # left bed
    (0x11, bytes.fromhex("a1234568")),  # right bed
    (0x02, bytes.fromhex("a1234569")),  # left airbag
    (0x13, bytes.fromhex("a1234570")),  # right temperature
)


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(f"Taly {message}")


def _checksum(data: bytes) -> int:
    if data[4] == 1:
        return sum(data) & 0xFFFF
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def _clock(fields: bytes, *, date_first: bool = False) -> None:
    day, time = (fields[:3], fields[3:]) if date_first else (fields[4:], fields[:4])
    date = datetime.strptime((day + time[:3]).hex(), "%y%m%d%H%M%S")
    _require(len(fields) == 7 and time[3] == date.isoweekday(), "clock or weekday")


def _report(family: int, operation: int, opcode: int, payload: bytes) -> bytes:
    return bytes((family, 10 + len(payload), operation, opcode)) + payload + bytes(2)


@dataclass
class _Bed:
    saved: int = 0x15
    light_memory: bytes = b"\x03\x01"
    light_on: bool = False
    running: bool = True
    massage: list[int] = field(default_factory=lambda: [2, 2, 2, 1])
    massage_memory: bytes = b"\x02\x02\x02\x01"
    alarm: bytes = bytes.fromhex("0100030b000000")

    def query(self, body: bytes) -> bytes:
        if body == b"\x01\0\x2a\x14" + bytes(10):
            features = bytes((self.saved, 1, 1, self.light_on, self.running, 0x0C))
            return body[:4] + features + bytes(6)
        _require(body[:4] == b"\x01\0\x1c\x14" and body[4] in range(1, 5), "bed query")
        code = body[4]
        if code == 3:
            _require(
                body[5] == 0 and body[6] <= 10 and body[7] <= 3 and not any(body[8:]), "lamp memory"
            )
            self.light_memory = body[6:8]
        else:
            _require(not any(body[5:]), "comfort query payload")
        if code == 1:
            self.massage_memory = bytes(self.massage)
        values = {
            1: b"",
            2: b"\0" + self.light_memory,
            3: b"\0" + self.light_memory,
            4: self.massage_memory,
        }
        return (body[:5] + values[code]).ljust(16, b"\0")

    def control(self, body: bytes) -> bytes | None:
        _require(body[:3] == b"\x05\0\0", "bed control prefix")
        arg, key = body[3:]
        presets = (5, 9, 10, 11, 15)
        if key in presets:
            mask = 1 << presets.index(key)
            saved = bool(self.saved & mask)
            if arg == (key << 4 | (15 if saved else 0)):
                self.saved ^= mask
                return body + bytes(2)
            _require(
                arg == (key << 4 | 1 if saved else 0) and (saved or key not in (10, 11)),
                "preset gate",
            )
        elif arg == 0 and key in (8, 0x6A):
            return None
        elif arg == 0 and key in (0x4A, 0x4B):
            self.light_on = key == 0x4A
            return None if self.light_on else body + bytes(2)
        elif key == 0x23 and (arg <= 9 or arg == 0x10):
            level = 10 if arg == 0x10 else arg
            self.light_on = bool(level)
            # The callback decoder gives 02:23 to leg massage first.
            return body[:3] + bytes((level, key, 0, 0))
        elif arg == 0 and 0x19 <= key <= 0x1B:
            return body + bytes(2)
        elif arg == 1 and 0x10 <= key <= 0x15:
            zone, down = divmod(key - 0x10, 2)
            low = int(zone == 2)
            level = max(low, min(3 + low, self.massage[zone] + (-1 if down else 1)))
            self.massage[zone] = level
            code = (0x1D, 0x20, 0x23)[zone] + level if level else 0
            return body[:3] + bytes((zone + 1, code, 0, 0))
        elif arg == 1 and 0x16 <= key <= 0x18:
            self.running = True
            self.massage[3] = key - 0x16
            return body[:3] + bytes((0, key, 0, 0))
        elif key == 0x1C and arg in (0, 1):
            self.running = bool(arg)
            if not arg:
                self.massage = [0, 0, 0, 0]
                return body + bytes(2)
        else:
            raise ValueError(f"Taly bed control {body.hex()}")
        return None


@dataclass
class _Air:
    count: int
    trial: bool
    pumps: int = 2
    strengths: bytes = b""
    timer: bytes = bytes(10)
    interval: bytes = bytes.fromhex("0010270000")
    tolerance: bytes = bytes(5)
    sequence: bytes = bytes(60)
    pressures: list[int] = field(default_factory=lambda: [51, 367] + [200] * 10)
    programs: dict[int, bytes] = field(default_factory=dict)

    def command(self, body: bytes) -> bytes | None:
        op, key = body[2:4]
        data = body[4:]
        if op == 1:
            if key == 0x17 and len(data) == 5 and not data[-1]:
                chamber = _chamber(data[:2], self.count)
                value = int.from_bytes(data[2:4], "little")
                _require(value <= (500 if self.trial else 90), "pressure range")
                self.pressures[chamber] = value
            elif self.trial:
                _require((key, data) in ((2, b""), (9, b"\0")), "trial program")
            elif key == 0x20:
                _require(
                    data
                    in ((b"\x01", b"\x02") if self.count == 3 else (b"\x02", b"\x03", b"\x04")),
                    "pump count",
                )
                self.pumps = data[0]
            else:
                keys = (0x10, 12, 0x1D, 0x12, 0x15) if self.count == 3 else (3, 0x12, 5, 4, 12)
                _require(key in (*keys, 6, 9) and data == b"\0", "airbag shortcut")
            return None

        if op == 2 and key == 9 and data == bytes(10):
            payload = bytes((0, 0, 0, self.pumps)) + bytes(6)
        elif op == 2 and key == 0 and self.trial and data == b"\0\xff\x0f":
            payload = data + b"".join(p.to_bytes(2, "little") for p in self.pressures)
        elif op == 3 and key == 0 and self.trial and len(data) == 62 and data[:2] == b"\0\x01":
            _require(all(x <= 12 for x in data[2::5]), "sequence chamber")
            self.sequence = data[2:]
            payload = data
        elif op == 2 and key == 1 and self.trial and data == b"\0":
            payload = data + self.sequence
        elif op == 3 and key == 5:
            _require(
                len(data) == 1 + 3 * self.count
                and not data[0]
                and data[1::3] == b"\x01" * self.count,
                "airbag layout",
            )
            self.strengths = payload = data
        elif op == 2 and key == 4 and data == b"\0":
            payload = self.strengths or b"\0" + b"\x01\x14\0" * self.count
        elif op == 3 and key == 0x10 and len(data) == 10 and data[:2] in (b"\0\x01", b"\0\xa1"):
            self.timer = payload = data
        elif op == 2 and key == 0x0C and data == b"\0":
            payload = self.timer
        elif self.trial and op == 3 and key == 0x14 and len(data) == 5 and not data[0]:
            self.interval = payload = data
        elif self.trial and op == 3 and key == 0x15 and len(data) == 5 and not data[0]:
            self.tolerance = payload = data
        elif self.trial and op == 2 and key in (15, 16) and data == bytes(2):
            payload = self.interval if key == 15 else self.tolerance
        elif (op, key) in ((2, 8), (3, 14)):
            modes = (
                (3,)
                if self.trial
                else (10, 12, 29, 18, 21)
                if self.count == 3
                else (3, 18, 5, 4, 12)
            )
            _require(
                len(data) == (3 if op == 2 else 10) and not data[0] and data[1] in modes,
                "massage mode",
            )
            mode = data[1]
            if op == 3:
                self.programs[mode] = data
            payload = self.programs.get(mode, bytes((0, mode)) + bytes(8))
        else:
            raise ValueError(f"Taly airbag operation {body.hex()}")
        return _report(0xFF, op, key, payload)


def _chamber(mask: bytes, count: int) -> int:
    value = int.from_bytes(mask, "little")
    _require(value.bit_count() == 1 and value < 1 << count, "invalid chamber mask")
    return value.bit_length() - 1


@dataclass
class _Temperature:
    v1: bool
    stereo: bool
    state: int = 2
    gear: int = 10
    alarm: bytes = bytes.fromhex("152d0125")
    enabled: bool = True
    history: bytes = bytes.fromhex("020a011c0100")
    schedule: bytes = bytes.fromhex("02010a001c000101")
    slave: int = 2

    def command(self, body: bytes) -> bytes | None:
        key = body[3]
        data = body[4:]
        _require(
            body[2] == 0 and len(data) == (10 if key in (2, 7, 0x11, 0x12, 0x13) else 6),
            "temperature header",
        )
        if key == 7 and data[:2] == bytes(2) and not data[-1]:
            _clock(data[2:9], date_first=True)
            return None
        if key == 0 and not any(data):
            flags = (
                self.state
                | (0x10 if self.enabled else 0)
                | (0x20 if self.stereo and self.schedule[1] & 16 else 0)
            )
            payload = bytes((0, flags, self.gear)) + self.alarm + b"\x17\x05\0"
        elif key == 2 and data[:2] == bytes(2) and data[2] < 24 and data[3] < 60 and not data[4]:
            self.alarm = data[2:4] + data[5:7]
            return None
        elif key == 3 and self.v1 and data[2] in (0, 1):
            self.enabled = bool(data[2])
            payload = data
        elif key in ((4, 5, 6) if self.v1 else (5,)):
            boost, self.gear, duration = data[1:4]
            _require(
                not any(data[4:]) and data[0] == 0 and (self.v1 or boost == 1),
                "temperature execution",
            )
            self.state = {4: 1, 5: 3 if boost else 2, 6: 0}[key]
            if key != 6 and not boost:
                change = bytes((self.gear, duration))
                self.history = bytes((self.state,)) + (
                    change + self.history[3:] if key == 5 else self.history[1:3] + change + bytes(1)
                )
            payload = data
        elif key == 10 and self.v1 and not any(data):
            payload = b"\0" + self.history
        elif key == 0x10 and self.stereo and not any(data):
            payload = bytes((0, 0, 0x99, self.slave, 0, 0))
        elif key in (0x11, 0x12, 0x13) and not self.v1:
            if key == 0x12:
                self.schedule = data[1:9]
                _require(
                    self.schedule[0] in (1, 2)
                    and (self.stereo or not (self.schedule[3] or self.schedule[5])),
                    "temperature schedule",
                )
            elif key == 0x13:
                self.schedule = self.schedule[:1] + data[2:3] + self.schedule[2:]
            else:
                _require(not any(data), "schedule query")
            flags = self.schedule[1]
            _require(flags in ((0, 1, 16, 17) if self.stereo else (0, 1)), "schedule flags")
            self.enabled = bool(flags & 1)
            if key == 0x13:
                self.state = self.schedule[0] if self.enabled else 0
                self.gear = (
                    (self.schedule[2] if self.state == 2 else self.schedule[4])
                    if self.enabled
                    else 0
                )
            payload = data if key == 0x13 else b"\0" + self.schedule + b"\0"
        else:
            raise ValueError(f"Taly temperature operation {body.hex()}")
        return _report(0xFE, 0, key, payload)


class TalyReceiver:
    def __init__(self, variant: str, scope: bytes, mac: bytes, *, single: bool) -> None:
        _, header, count = _ROUTES[variant]
        self.pin_header = bytes.fromhex(header)
        self.scope = scope
        self.mac = mac
        self.slots = (_SLOTS[1:] if single else _SLOTS) if variant == "hub-a3" else ()
        self.beds = {s: _Bed() for role, s in self.slots if role & 15 == 1}
        if variant == "bedstead":
            self.beds[scope] = _Bed()
        self.air_scope = _SLOTS[2][1] if self.slots else scope
        self.temp_scope = _SLOTS[3][1] if self.slots else scope
        self.air = (
            _Air(count, variant == "sealy-trial", pumps=1 if count == 3 else 2) if count else None
        )
        self.temp = (
            _Temperature(variant == "mono-v1", variant == "stereo-v2")
            if self.slots or self.pin_header[0] == 0xFE
            else None
        )
        if self.temp and self.temp.stereo:
            self.temp.schedule = bytes.fromhex("02110a022d030102")
        self._reset()

    def _reset(self) -> None:
        self.subscribed = self.admitted = False
        self.inventory = -1
        self.partial = b""
        self.last_chunk_ms = 0
        self.held: tuple[bytes, bytes, int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._reset()
        elif action == "before":
            _require(
                self.admitted and self.held is None and not self.partial,
                "unfinished setup, gesture or frame",
            )
        else:
            return self.respond_gatt(action, _SERVICE, uuid, data, now_ms, notify)
        return b""

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        _require(service == _SERVICE, "wrong service")
        if action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
            return b""
        _require(
            action == "write" and uuid == _WRITE and self.subscribed, "expected FFE3 after FFE1"
        )
        if self.partial:
            _require(now_ms - self.last_chunk_ms >= 50, "fragment gap")
        frame = self.partial + data
        _require(len(frame) >= 8, "short frame")
        size = {1: frame[7], 5: 11, 0xFD: frame[5], 0xFE: frame[5], 0xFF: frame[5]}.get(frame[4], 0)
        _require(
            10 <= size <= 72 and len(data) == min(20, size - len(self.partial)), "fragment size"
        )
        if len(frame) < size:
            self.partial = frame
            self.last_chunk_ms = now_ms
            return b""
        self.partial = b""
        _require(_checksum(frame[:-2]) == int.from_bytes(frame[-2:], "little"), "checksum")
        self._packet(frame[:4], frame[4:-2], now_ms, notify)
        return b""

    def _packet(self, scope: bytes, body: bytes, now: int, notify: Notify) -> None:
        family = body[0]
        response_scope = scope
        reply: bytes | None
        if not self.admitted:
            expected_scope = _BROADCAST if self.pin_header[0] == 0xFE else self.scope
            _require(
                scope == expected_scope and body[:11] == self.pin_header + self.mac, "PIN check"
            )
            self.admitted = body[11:] == b"\xff" * 3
            response_scope = self.scope
            header = bytes.fromhex("01002b14af") if family == 1 else self.pin_header
            reply = header + bytes(6) + bytes((0xAA if self.admitted else 0xBB,)) + bytes(4)
        elif self.held:
            target, release, direction, start = self.held
            _require(scope == target and body == release, "wrong movement release")
            if family == 0xFF:
                _require(now - start >= 97 and self.air is not None, "early chamber release")
                assert self.air is not None
                chamber = _chamber(body[4:6], 12)
                change = max(1, (now - start - 97) // 100)
                value = self.air.pressures[chamber] + (change if direction == 16 else -change)
                self.air.pressures[chamber] = min(500, max(0, value))
            self.held = None
            return
        elif self.slots and (family == 0xFD or body[:3] == b"\x01\0\x26"):
            reply = self._hub(scope, body)
        elif self.slots and self.inventory != len(self.slots):
            raise ValueError("Taly incomplete hub inventory")
        elif family == 1 and scope == _BROADCAST:
            reply = self._broadcast(body)
        elif (bed := self.beds.get(scope)) is not None and family == 1:
            reply = bed.query(body)
        elif scope in self.beds and family == 5:
            if body[:4] == b"\x05\0\0\0" and body[4] in (0, 3, 4, 6, 7):
                if body[4]:
                    self.held = (scope, b"\x05\0\0\0\0", body[4], now)
                return
            reply = self.beds[scope].control(body)
        elif self.air and scope == self.air_scope and family == 0xFF:
            if body[:4] == b"\xff\x0d\x01\x01":
                _require(self.air.trial and body[6] in (1, 16), "chamber jog")
                _chamber(body[4:6], 12)
                self.held = (scope, body[:6] + b"\0", body[6], now)
                return
            reply = self.air.command(body)
        elif self.temp and scope == _BROADCAST and family == 0xFE:
            response_scope = self.temp_scope
            reply = self.temp.command(body)
        else:
            raise ValueError(f"Taly unowned scope or command {scope.hex()} {body.hex()}")
        if reply is not None:
            notify(_NOTIFY, response_scope + reply)

    def _hub(self, scope: bytes, body: bytes) -> bytes | None:
        if scope == self.scope and body[:6] == bytes.fromhex("fd1403040000") and not body[-1]:
            _clock(body[6:13])
            return None
        if scope == self.scope and body == bytes.fromhex("fd0b020300"):
            _require(self.inventory == len(self.slots), "missing hub slots")
            return _report(0xFD, 2, 3, b"\0\x03" + bytes(8))
        _require(
            scope == _BROADCAST and body[:4] == bytes.fromhex("01002614") and not any(body[6:]),
            "inventory scope",
        )
        if body[4:6] == b"\x01\0":
            self.inventory = 0
            return bytes.fromhex("0100271411") + bytes((len(self.slots),)) + bytes(10)
        index = body[5]
        _require(body[4] == 2 and self.inventory == index < len(self.slots), "slot order")
        self.inventory += 1
        role, address = self.slots[index]
        return (
            bytes.fromhex("0100271412") + bytes((index, role, 3, 4)) + address[::-1] + b"\x08\0\0"
        )

    def _broadcast(self, body: bytes) -> bytes | None:
        if body[:4] == bytes.fromhex("01000111"):
            _clock(body[4:])
            # Generic sync_clock probes also run on air-only routes, which
            # do not advertise a bed clock or return a bed alarm.
            if not self.beds:
                return None
            _require(len(self.beds) == 1, "ambiguous alarm query")
            return next(iter(self.beds.values())).alarm
        _require(len(self.beds) == 1, "ambiguous bed broadcast")
        if body == bytes.fromhex("01000c0b0f"):
            return bytes.fromhex("01000c0b000000")
        _require(body[:4] == bytes.fromhex("01000213") and body[4] in (1, 0xA1), "alarm header")
        datetime.strptime(body[5:8].hex(), "%H%M%S")
        _require(
            not body[8] & 1
            and body[9] == int(not body[8])
            and body[10] <= 2
            and max(body[11:]) <= 1,
            "alarm fields",
        )
        bed = next(iter(self.beds.values()))
        bed.alarm = (
            bytes.fromhex("01000413")
            + bytes((0x0F if body[4] == 1 else 0xAF,))
            + body[5:]
            + bytes(2)
        )
        return bed.alarm

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


def _air(operation: str, **kwargs: object) -> Description:
    return {"service": "taly.airbag", "data": {"operation": operation, **kwargs}}


def _temperature(operation: str, **kwargs: object) -> Description:
    return {"service": "taly.temperature", "data": {"operation": operation, **kwargs}}


def _alarm() -> Description:
    request = {
        "alarm": {
            "reference_time": "local_start",
            "record_identity": None,
            "enabled": True,
            "hour": 7,
            "minute": 15,
            "weekdays": [0, 2],
            "wake_action": "zero_g",
            "massage": True,
            "sound": "alarm",
        }
    }
    return steps(
        method("check_alarm", request),
        {**method("configure_alarm", request), "bind": "alarm_record_identity"},
    )


def build(route: Route) -> Recipe | None:
    variant = route.variant
    if route.bed_type != "taly" or variant not in _ROUTES:
        return None
    name = route.entry_data.get("ble_device_name")
    if not isinstance(name, str):
        return None
    name = name.upper().translate(str.maketrans(":;<=>?", "ABCDEF"))
    if not re.fullmatch(_ROUTES[variant][0], name):
        return None
    scope = bytes.fromhex(name.rsplit("-", 1)[1])
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if (
        scope == _BROADCAST
        or not {_NOTIFY, _WRITE} <= set(services.get(_SERVICE, ()))
        or not {"notify", "indicate"} & set(props.get(_NOTIFY, props.get("*", ("notify",))))
        or not {"write", "write-without-response"}
        & set(props.get(_WRITE, props.get("*", ("write",))))
        or (
            not route.layout.get("service_scoped")
            and any(
                s != _SERVICE and {_NOTIFY, _WRITE}.intersection(chars)
                for s, chars in services.items()
            )
        )
    ):
        return None
    mac = bytes.fromhex(route.entry_data.get("address", "AA:BB:CC:DD:EE:FF").replace(":", ""))
    bed = TalyReceiver(variant, scope, mac, single=route.receiver_options.get("single_bed") is True)
    extra: dict[str, Description] = {}
    observe: dict[str, tuple[str, ...]] = {}
    finite = None
    if len(bed.beds) == 1:
        extra["alarm:enabled_0715"] = _alarm()
        observe["alarm:enabled_0715"] = ("bed",)
    if variant == "bedstead":
        extra["memory:save_lit"] = steps(method("set_light_level", 10), press("save_light_memory"))
        extra["fault:link_loss"] = method("move_back_up")
        extra["recovered:back_down"] = method("move_back_down")
        observe["recovered:back_down"] = ("bed",)
    elif bed.slots:
        finite = FiniteProbe(method("hold_control", "right_back_up", 2000), 1000, 500)
        extra["memory:right_save_recall"] = steps(
            press("right_save_memory_2"), press("right_memory_2")
        )
        observe["memory:right_save_recall"] = ("bed", "slots", "hub_features")
        observe["taly:refresh"] = ("temperature",)
    elif bed.air:
        if bed.air.trial:
            finite = FiniteProbe(method("hold_control", "inflate_chamber_11", 2000), 1000, 500)
            extra["air:save_sequence"] = _air("save_sequence", steps=((10, 32, 45),))
            extra["air:read_sequence"] = _air("read_sequence")
            extra["air:interval"] = _air("interval", interval=30)
            extra["air:tolerance"] = _air("tolerance", upper=2.5, lower=1.5)
            extra["air:pressure"] = _air("target_pressure", chamber=11, pressure=24.5)
        else:
            finite = FiniteProbe(press("back_massage"), 5, 3, cancel_only=True)
            mode = 10 if bed.air.count == 3 else 5
            extra["air:massage"] = _air("massage", mode=mode, strength=3.7, duration=2)
            extra["air:read_massage"] = _air("read_massage", mode=mode)
            extra["air:pumps"] = _air("pumps", pumps=2 if bed.air.count == 3 else 4)
        extra["air:save_pressures"] = _air(
            "save_pressures", pressures=tuple(i % 6 + 1 for i in range(bed.air.count))
        )
        extra["air:timer"] = _air(
            "timer", hour=22, minute=15, end_hour=6, end_minute=45, weekdays=(0, 2)
        )
        extra["air:refresh"] = _air("refresh")
        observe["air:refresh"] = ("airbag",)
        if bed.air.trial:
            extra["air:read_after_jog"] = steps(
                method("hold_control", "deflate_chamber_11", 500), _air("refresh")
            )
            observe["air:read_after_jog"] = ("airbag",)
    elif bed.temp:
        finite = FiniteProbe(press("temperature_super_cool"), 10, 3, cancel_only=True)
        observe["taly:refresh"] = ("temperature",)
        if bed.temp.v1:
            extra["temperature:save_alarm"] = _temperature(
                "save_alarm", hour=6, minute=37, mode=1, gear=32
            )
        elif bed.temp.stereo:
            extra["temperature:slave_schedule"] = _temperature(
                "save_schedule",
                hour=21,
                minute=45,
                enabled=False,
                subordinate=True,
                cold_slave=2,
                hot_gear=45,
                hot_slave=3,
                hot_duration=2,
            )
        extra["temperature:read_back"] = _temperature("refresh")
        observe["temperature:read_back"] = ("temperature",)
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        finite=finite,
        renew=(1250, 750) if variant == "bedstead" else None,
        extra=extra,
        observe_after=observe,
        loss_after_ms=100 if variant == "bedstead" else None,
    )
