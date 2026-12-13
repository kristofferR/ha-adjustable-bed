"""Comfort Bed 1.0.2, ComfortCareBed enum86, frozen report E04–E06 and E08–E21.

N1 is the report's raw P1 transport and W1 its framed P2 transport. Both
emit the frozen capability vectors on the ordered startup probes. Their
presence and arrival at write completion are synthetic, since hardware
traffic is unverified. N1's two 01 probes are distinguished only by order.
Track the held motion key by addressed side, without simulating travel or
inventing a completion acknowledgement. Zero long-press codes do not release it.
"""

from dataclasses import dataclass

from . import Notify, Recipe, Route


@dataclass(frozen=True)
class _Transport:
    service: str
    write: str
    notify: str
    raw: bool
    startup: tuple[bytes, bytes, bytes]


_TRANSPORTS = (
    _Transport(
        "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
        "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
        "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
        True,
        (b"\x00", b"\x01", b"\x01"),
    ),
    _Transport(
        "0000fee9-0000-1000-8000-00805f9b34fb",
        "d44bc439-abfd-45a2-b575-925416129600",
        "d44bc439-abfd-45a2-b575-925416129601",
        False,
        (bytes.fromhex("6e02010071"), bytes.fromhex("6e08010178"), bytes.fromhex("6e0a000179")),
    ),
)
_REPORTS = (None, bytes.fromhex("6e09010078"), bytes.fromhex("6e0e00037f"))
_MOTION = frozenset((0x24, 0x25, 0x26, 0x27, 0x29, 0x2A))
_STOP = 0x6E
_TAPS = frozenset((
    0x00, 0x31, 0xBC, 0x3C,  # Long fallback, reset, sync, bed light.
    0x58, 0x46, 0x45, 0x59, 0x2E, 0x2F,  # Recall.
    0x64, 0x69, 0x66, 0x65, 0x2B, 0x2C,  # Save.
    0x4C, 0x4E, 0x48, 0x5E, 0x5F, 0x63, 0x61,  # Massage keys and timers.
))


class _ComfortBed:
    def __init__(self, transport: _Transport) -> None:
        self.transport = transport
        self.motion: dict[int, int] = {}
        self._subscribed = False
        self._startup_step = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        transport = self.transport
        if action == "before":
            if self._startup_step != len(transport.startup):
                raise ValueError("incomplete Comfort Bed startup")
            if self.motion:
                raise ValueError("Comfort Bed movement crossed a command boundary without STOP")
        elif action == "disconnect":
            self._subscribed = False
            self._startup_step = 0
            self.motion.clear()
        elif action == "subscribe" and uuid == transport.notify:
            self._subscribed = True
        elif action == "write" and uuid == transport.write and self._subscribed:
            if self._startup_step < len(transport.startup):
                if data != transport.startup[self._startup_step]:
                    raise ValueError(f"unexpected Comfort Bed startup frame {data.hex()}")
                report = _REPORTS[self._startup_step]
                self._startup_step += 1
                if report is not None:
                    notify(transport.notify, report)
            else:
                self._control(data)
        else:
            raise ValueError("unexpected Comfort Bed GATT operation")
        return b""

    def _control(self, data: bytes) -> None:
        if self.transport.raw:
            if len(data) != 1:
                raise ValueError("Comfort Bed N1 requires one command byte")
            side, code = 0, data[0]
        else:
            if len(data) != 5 or data[:2] != b"\x6e\x01" or data[2] not in (0, 1):
                raise ValueError("invalid Comfort Bed W1 command header or side")
            if sum(data[:4]) & 0xFF != data[4]:
                raise ValueError("invalid Comfort Bed W1 checksum")
            side, code = data[2:4]
        if code in _MOTION:
            self.motion[side] = code
        elif code == _STOP:
            self.motion.pop(side, None)
        elif code not in _TAPS:
            raise ValueError(f"unknown Comfort Bed command {code:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "comfort_bed" or route.variant is not None:
        return None
    for transport in _TRANSPORTS:
        if route.layout.get("services") == {transport.service: [transport.write, transport.notify]}:
            return Recipe(
                _ComfortBed(transport),
                observe_after_notify=("comfort_bed_capability_replies",),
                timed_lease=True,
                extra={
                    f"long:{control}": {"method": "hold_control", "args": [control, 3000], "kwargs": {}}
                    for control in ("reset", "sync", "timer_10", "timer_20", "timer_30")
                },
            )
    return None
