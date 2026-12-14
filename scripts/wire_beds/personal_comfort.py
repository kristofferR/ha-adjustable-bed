"""Personal Comfort 2.6.1 (com.personalcomfortbed2, A58), corrected P1–P6.

The F1/F2 corrections concern app routing and UI gates. Each PF4 base here
is a single physical destination. There is no in-frame base side selector,
position feedback, or alarm. Only the V2 light can be read back on a base.

GATT properties, initial readings, notification envelopes and latency, pump
travel, BUSY, a failed read and link loss are synthetic. An air target is a
finite operation. Cancelling a request does not stop a V3 or RA pump.
"""

from __future__ import annotations

import asyncio
import re

from scripts.wire_calls import method, press, set_value

from . import FiniteProbe, Notify, ReadDenied, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
_V3_WRITE = "0000ffe9" + _SIG
_V3_NOTIFY = "0000ffe4" + _SIG
_V5_WRITE = "0000ffe1" + _SIG
_V5_NOTIFY = "0000ffe2" + _SIG
_RA_FIRMWARE = "00002a26" + _SIG
_RA_NOTIFY = "084103c2-3350-4fec-9900-84e468c702df"
_RA_WRITE = ("95ae8e50-29af-47bc-aa34-55daac0202df", "ace41e3d-1e48-4fac-bcae-43d7e7d202df")
_RA_READ = ("a3cded49-47e6-4d77-8e10-3e2c5d6602df", "0638f1b8-f242-4c47-b5b1-a07623cc02df")
_MALOUF = "d44bc439-abfd-45a2-b575-925416129600"
_V1 = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
_SUFFIX = "-f324-29c3-38d1-85c0c2e86885"
_AXES = ("db801020" + _SUFFIX, "db801021" + _SUFFIX, "db801022" + _SUFFIX)
_LIGHT = "db8010a0" + _SUFFIX
_WAVE = "db801080" + _SUFFIX
_PRESET = "db8010d0" + _SUFFIX
_MASSAGE = ("db801061" + _SUFFIX, "db801060" + _SUFFIX)

# Only these explicit service/characteristic routes are covered.
_ROLES = {
    "anm3": {
        "0000ffe5" + _SIG: {_V3_WRITE: "write"},
        "0000ffe0" + _SIG: {_V3_NOTIFY: "notify"},
    },
    "anm5": {"0000ffe0" + _SIG: {_V5_WRITE: "write", _V5_NOTIFY: "notify"}},
    "ra": {
        "0000180a" + _SIG: {_RA_FIRMWARE: "read"},
        "57e34968-7076-417f-b645-4789bd9e02df": {
            **dict.fromkeys(_RA_WRITE, "write"),
            **dict.fromkeys(_RA_READ, "read"),
            _RA_NOTIFY: "notify",
        },
    },
    "malouf": {"0000fee9" + _SIG: {_MALOUF: "write"}},
    "reverie_v1": {"1b1d9641-b942-4da8-89cc-98e6a58fbd93": {_V1: "write"}},
    "reverie_v2": {
        "db801000" + _SUFFIX: dict.fromkeys((*_AXES, _PRESET, _LIGHT, *_MASSAGE, _WAVE), "write")
    },
}


class _Air:
    notifier: str
    subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.notifier and not self.subscribed:
            self.subscribed = True
        elif action == "disconnect":
            self.subscribed = False
        elif action == "before":
            self.check_complete()
        elif self.subscribed:
            return self.exchange(action, uuid, data, now_ms, notify)
        else:
            raise ValueError("Expected the air unit's status subscription")
        return b""

    def check_complete(self) -> None:
        """A new action must not silently discard an unfinished query."""

    def exchange(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        raise NotImplementedError

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


class ANM3(_Air):
    """P1. One outstanding preparation, followed by its target, ACK and readback."""

    notifier = _V3_NOTIFY
    _CURRENT = bytes.fromhex("5504830000000003dfaa")
    _ACK = bytes.fromhex("5504850000000000deaa")

    def __init__(self, *, busy_first: bool = False) -> None:
        self.values = {3: 50, 2: 40}
        self.busy_first = busy_first
        self.pending: bytes | None = None
        self.ack_due = False
        self.query_due = False
        self.initialized = False

    def check_complete(self) -> None:
        if self.ack_due or self.query_due:
            raise ValueError("Missing V3 acknowledgment or readback")
        # A late READY from a cancelled operation cannot authorize the next target.
        self.pending = None

    def exchange(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action != "write" or uuid != _V3_WRITE:
            raise ValueError("Wrong V3 endpoint")
        if self.ack_due:
            if data != self._ACK:
                raise ValueError("Expected V3 acknowledgment")
            self.ack_due = False
            self.query_due = True
        elif data == self._CURRENT:
            self.query_due = False
            self.initialized = True
            notify(
                self.notifier,
                bytes((0x55, 4, 0x83, 0, self.values[2], self.values[3], 0, 0, 0, 0xAA)),
            )
        elif self.query_due or not self.initialized:
            raise ValueError("Expected V3 current-pressure query")
        elif (
            len(data) != 10
            or data[:2] != b"\x55\x04"
            or data[5:7] != b"\x00\x00"
            or data[-1] != 0xAA
            or sum(data[:8]) % 256 != data[8]
        ):
            raise ValueError("Invalid V3 frame or checksum")
        else:
            op, head, target, side = data[2], data[3], data[4], data[7]
            if (
                side not in self.values
                or not 5 <= target <= 50
                or head != (target if side == 3 else 0)
            ):
                raise ValueError("Invalid V3 target or side fields")
            if op == 0x69:
                self.pending = None
                if self.busy_first:
                    self.busy_first = False
                    notify(self.notifier, b"\x55\x04\x88")
                else:
                    # Let the finite probes cancel while the READY reply is in flight.
                    def ready() -> None:
                        self.pending = data[3:8]
                        notify(self.notifier, b"\x55\x04\x69")

                    asyncio.get_running_loop().call_later(0.05, ready)
            elif (
                data[3:8] == self.pending
                and target != self.values[side]
                and op == (1 if target > self.values[side] else 2)
            ):
                self.pending = None
                self.ack_due = True
                self.values[side] = target
                notify(self.notifier, data[:3])
                notify(self.notifier, b"\x55\x04\x85")
            else:
                raise ValueError("V3 direction or target does not match preparation")
        return b""


class ANM5(_Air):
    """P2. The two pressure channels change only when the adjustment completes."""

    notifier = _V5_NOTIFY
    _TARGETS = frozenset(n * 66 // 45 for n in range(46))

    def __init__(self) -> None:
        self.pressures = [33, 66]
        self.pending: tuple[int, int, int] | None = None
        self.selects = 0
        self.initialized = False

    def check_complete(self) -> None:
        if self.selects:
            raise ValueError("Incomplete V5 pressure query")

    def exchange(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action != "write" or uuid != _V5_WRITE:
            raise ValueError("Wrong V5 endpoint")
        polling = self.pending is not None
        if self.pending is not None and now_ms >= self.pending[2]:
            channel, pressure, _ = self.pending
            self.pressures[channel] = pressure
            self.pending = None
        if data == b"C>TPCH>0\n" and self.selects < 2:
            self.selects += 1
        elif data == b"R>SP\n" and (self.selects == 2 or (not self.selects and polling)):
            self.selects = 0
            self.initialized = True
            left, right = self.pressures
            notify(
                self.notifier,
                f"RET>SP>00{int(self.pending is not None):02X}42{left:02X}{right:02X}0042".encode(),
            )
        elif self.selects or not self.initialized:
            raise ValueError("Expected two V5 channel selects followed by the pressure query")
        elif data == b"C>STOPN\n":
            self.pending = None
        elif match := re.fullmatch(rb"C>SETP>([01])>(0|[1-9][0-9]?)\n", data):
            channel, pressure = map(int, match.groups())
            if pressure not in self._TARGETS or self.pending:
                raise ValueError("Unexpected V5 pressure or overlapping adjustment")
            self.pending = channel, pressure, now_ms + 1100
        else:
            raise ValueError("Invalid V5 pressure command")
        return b""


class RA(_Air):
    """P3. Firmware .04 halves the first pressure byte on each independent read."""

    notifier = _RA_NOTIFY

    def __init__(self, *, retry_readback: bool = False) -> None:
        self.raw = [50, 50]
        self.firmware_read = False
        self.retry_readback = retry_readback
        self.requested: str | None = None

    def exchange(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "read" and uuid == _RA_FIRMWARE:
            self.firmware_read = True
            return b"71RU2265.04"
        if not self.firmware_read:
            raise ValueError("Expected RA firmware before pressure")
        if action == "read" and uuid in _RA_READ:
            if self.requested is not None and self.requested != uuid:
                raise ValueError("RA readback on the wrong side")
            if self.requested and self.retry_readback:
                self.retry_readback = False
                raise ReadDenied("RA pressure temporarily unavailable")
            self.requested = None
            return bytes([self.raw[_RA_READ.index(uuid)]])
        if (
            action != "write"
            or uuid not in _RA_WRITE
            or len(data) != 3
            or data[1:] != b"\x0f\x0f"
            or data[0] not in range(10, 101, 2)
        ):
            raise ValueError("Invalid RA pressure target or endpoint")
        side = _RA_WRITE.index(uuid)
        self.requested = _RA_READ[side]
        if self.raw[side] != data[0]:
            # Pick one of the documented status zones per side. Writes are side-wide.
            status = 3 if side == 0 else 6
            if self.raw[side] > data[0]:
                status <<= 8
            notify(self.notifier, status.to_bytes(2))
            self.raw[side] = data[0]
            asyncio.get_running_loop().call_later(0.1, notify, self.notifier, b"\0\0")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        # Startup reads occur during the harness's first inherited motor probe.
        if not declared and (name, error, detail) == ("head_up", "unsupported", ""):
            return "The RA air unit has no base motors"
        return None


class Base:
    """P4 refresh, P5 global release and P6 per-axis release on a PF4."""

    loss_deadline_ms = 1000

    def __init__(self, variant: str) -> None:
        self.variant = variant
        self.motion: str | None = None
        self.last_ms = 0
        self.wave = 0
        self.light = b"d"
        self.interrupted: str | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted = self.motion
            self.motion = None
            self.wave = 0
        elif action == "before":
            if self.variant != "malouf" and self.motion:
                raise ValueError("Missing base release")
            self.motion = None  # Malouf ends by ceasing refresh.
        elif self.variant == "reverie_v2" and action == "read" and uuid == _LIGHT:
            return self.light
        elif action != "write":
            raise ValueError("Unexpected base GATT operation")
        elif self.variant == "malouf" and uuid == _MALOUF:
            self._malouf(data, now_ms)
        elif self.variant == "reverie_v1" and uuid == _V1:
            self._v1(data)
        elif self.variant == "reverie_v2" and len(data) == 1:
            self._v2(uuid, data)
        else:
            raise ValueError("Wrong base endpoint or frame length")
        return b""

    def _malouf(self, data: bytes, now_ms: int) -> None:
        if len(data) != 5 or data[:3] != b"\x6e\x01\0" or sum(data[:4]) % 256 != data[4]:
            raise ValueError("Invalid Malouf frame, side or checksum")
        key = data[3]
        if self.motion is not None and (self.motion != data.hex() or now_ms - self.last_ms != 200):
            raise ValueError("Expected the same Malouf key at 200 ms")
        if key in (0x24, 0x25, 0x26, 0x27, 0x3F, 0x40):
            self.motion = data.hex()
            self.last_ms = now_ms
        elif key not in bytes.fromhex("2b 2c 2e 2f 31 3c 45 46 47 48 4c 4d 4e 4f"):
            raise ValueError("Unreachable Malouf key")

    def _v1(self, data: bytes) -> None:
        if data == b"\x55\xff\xaa":
            self.motion = None
        elif self.motion:
            raise ValueError("Expected global V1 release")
        elif data in (b"\x55\x01\x54", b"\x55\x03\x56", b"\x55\x02\x57", b"\x55\x04\x51"):
            self.motion = _V1
        elif len(data) == 4 and data[0] == 0x55 and data[2] == 0xCC:
            wave = self.wave % 5 + 1
            if data[1] != 0x40 + wave or data[3] != 0x55 ^ data[1] ^ 0xCC:
                raise ValueError("Invalid V1 wave or XOR")
            self.wave = wave
        elif data not in (
            b"\x55\x15\x40",
            b"\x55\x05\x50",
            b"\x55\x16\x43",
            b"\x55\x5b",
            b"\x55\x31\x64",
            b"\x55\x32\x67",
            b"\x55\x35\x60",
        ):
            raise ValueError("Unknown V1 key or checksum")

    def _v2(self, uuid: str, data: bytes) -> None:
        if self.motion and (uuid != self.motion or data != b"\0"):
            raise ValueError("Expected release on the active V2 axis")
        if uuid in _AXES and data[0] in (0, 1, 2):
            self.motion = uuid if data[0] else None
        elif uuid == _LIGHT and data[0] in (0, 100):
            self.light = data
        elif uuid == _WAVE and data[0] in (0, self.wave % 5 + 1):
            if data[0]:
                self.wave = data[0]
        elif not (
            (uuid in _MASSAGE and data[0] == 50)
            or (uuid == _PRESET and data[0] in (1, 2, 3, 4, 5, 132, 133))
        ):
            raise ValueError("Invalid V2 destination or value")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if (
                self.variant == "reverie_v2"
                and self.interrupted == _AXES[1]
                and (name, error, detail)
                == (
                    "fault:link_loss",
                    "ConnectionError",
                    "Personal Comfort operation lost its physical session",
                )
            ):
                return "The link dropped after head up, before release on its original session"
            return None
        if (
            name in {"lumbar_up", "lumbar_down"}
            or (self.variant == "reverie_v1" and name in {"pillow_up", "pillow_down"})
        ) and (error, detail) == (
            "ValueError",
            "Choose an available motor and a hold up to 60 seconds",
        ):
            return "The base wrapper lacks lumbar movement and V1 also lacks pillow movement"
        if (
            self.variant == "reverie_v1"
            and name in {"memory_program_1", "memory_recall_1"}
            and (error, detail) == ("ValueError", "This base does not support the requested memory")
        ):
            return "V1 public memory operations show an unavailable alert without a write"
        if self.variant == "reverie_v2" and (name, error, detail) == (
            "lumbar_stop",
            "KeyError",
            "'lumbar'",
        ):
            return "V2 has no lumbar characteristic to release"
        if name == "massage_toggle" and (error, detail) == (
            ("ValueError", "Unsupported base action")
            if self.variant == "malouf"
            else ("KeyError", "'massage_toggle'")
        ):
            return (
                "The bases have separate head, foot, pattern and off keys, no global massage toggle"
            )
        return None


def build(route: Route) -> Recipe | None:
    variant = route.variant
    if route.bed_type != "personal_comfort" or variant is None or variant not in _ROLES:
        return None
    services, props = route.layout.get("services", {}), route.layout.get("properties", {})
    for service, roles in _ROLES[variant].items():
        for uuid, role in roles.items():
            permissions = props.get(uuid, props.get("*", ()))
            if (
                uuid not in services.get(service, ())
                or role not in permissions
                or (uuid == _LIGHT and "read" not in permissions)
            ):
                return None
    if variant == "anm3":
        return Recipe(
            ANM3(busy_first=route.receiver_options.get("busy_first", False)),
            finite=FiniteProbe(
                set_value("number", "personal_comfort_left_firmness", 20), 35, 15, cancel_only=True
            ),
            extra={
                "left:20": method("set_firmness", "left", 20),
                "left:40": method("set_firmness", "left", 40),
                "left:unchanged": method("set_firmness", "left", 40),
                "right:20": method("set_firmness", "right", 20),
                "right:35": method("set_firmness", "right", 35),
            },
        )
    if variant == "anm5":
        return Recipe(
            ANM5(),
            finite=FiniteProbe(
                set_value("number", "personal_comfort_left_firmness", 30), 1000, 200
            ),
            extra={
                "left:30": method("set_firmness", "left", 30),
                "right:unchanged": method("set_firmness", "right", 50),
            },
        )
    if variant == "ra":
        return Recipe(
            RA(retry_readback=route.receiver_options.get("retry_readback", False)),
            finite=FiniteProbe(
                set_value("number", "personal_comfort_left_firmness", 25), 250, 80, cancel_only=True
            ),
            extra={
                "left:25": method("set_firmness", "left", 25),
                "left:unchanged": method("set_firmness", "left", 25),
                "right:25": method("set_firmness", "right", 25),
            },
        )
    if route.entry_data.get("product_type") != "pf4":
        return None
    extra = {}
    if variant != "malouf":
        extra = {f"wave:step_{i}": press("personal_comfort_massage_mode") for i in range(3, 7)}
    if variant == "reverie_v2":
        extra["fault:link_loss"] = method("move_head_up")
        extra["after_reconnect:toggle"] = method("lights_toggle")
        extra["after_reconnect:read"] = method("read_light_state")
        extra["after_reconnect:head"] = method("move_head_up")
    return Recipe(
        Base(variant),
        lease_control="head_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=50 if variant == "reverie_v2" else None,
    )
