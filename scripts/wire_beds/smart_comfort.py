"""Smart Comfort P1 receiver, from com.synargy.okin 1.1.0 and com.synergy.okin 2.2.0.

SYNARGY E03–E08 and Synergy's command, GATT, notification and ripple tables
agree on both frame directions. SYNARGY alone waits 500 ms after service
discovery before subscribing. The apps leave ATT write mode to Android.

Both cases keep the synthetic all-accessory TurnSeat from the previous
capture. Each seat starts with Synergy's device-fields vector. We model
independent accessories because their writes and queries carry a seat mask.
Travel rate, initial and saved positions, and telemetry cadence are synthetic.
The app consumes unsolicited ripple frames. We sample them on refresh and
release for deterministic capture, without modeling a write acknowledgment.
"""

from dataclasses import dataclass, field

from . import Notify, Recipe, Route

BED_TYPES = ("smart_comfort_synargy", "smart_comfort_synergy")
_SIG = "-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe9" + _SIG
_STATUS = "0000ffe4" + _SIG
_NAME = "0000ff91" + _SIG
_SEATS = {1: 0, 2: 1, 4: 2}
_AXES = (0x1F3C, 0x2E5B, 0x272C)
_VELOCITY = {
    0x0001: (1, 0, 0), 0x0002: (-1, 0, 0),
    0x0004: (0, 1, 0), 0x0008: (0, -1, 0),
    0x0040: (0, 0, 1), 0x0080: (0, 0, -1), 0x3001: (-1, -1, -1),
}
_SAMPLE_INTERVAL_MS = 350
# Memory button down sends 0x4000. Its firmware effect is unknown.
_MEMORY_KEYS = (0x1001, 0x1002, 0x2001, 0x2002, 0x4000)


def _frame(body: bytes) -> bytes:
    return body + bytes((255 - sum(body) % 256,))


type _Offsets = tuple[int, int, int]


@dataclass
class _Seat:
    offsets: _Offsets = (0, 0, 0)
    saved: dict[int, _Offsets] = field(default_factory=dict)
    read_level: int = 100
    base_level: int = 30
    rgb: tuple[int, int, int] = (18, 52, 86)
    read_on: bool = True
    base_on: bool = True
    cup_on: bool = True

    def device_fields(self) -> bytes:
        return bytes((
            0, self.read_level, not self.read_on, 0, not self.cup_on,
            *self.rgb, self.base_level, not self.base_on,
        ))


class SmartComfort:
    def __init__(self, *, initial_back: int = 0) -> None:
        self.subscribed = False
        self.name: str | None = None
        self.seats = (_Seat((0, initial_back, 0)), _Seat(), _Seat())
        self._motion: tuple[int, int] | None = None
        self._motion_at = self._sample_at = 0

    def _ripple(self, seat: _Seat, notify: Notify) -> None:
        if self.subscribed:
            counters = b"".join((0x80000000 + value).to_bytes(4, "little") for value in seat.offsets)
            notify(_STATUS, _frame(b"\xb0\xb1\xb2" + counters))

    def _motor(self, address: int, key: int, now: int, notify: Notify) -> None:
        if key and key not in _VELOCITY and key not in _MEMORY_KEYS:
            raise ValueError(f"unknown Smart Comfort motor/memory key: {key:04x}")
        if self._motion is not None:
            moving, direction = self._motion
            seat = self.seats[moving]
            elapsed = now - self._motion_at
            head, back, lumbar = (
                min(limit, max(0, value + elapsed * rate))
                for limit, value, rate in zip(_AXES, seat.offsets, _VELOCITY[direction], strict=True)
            )
            seat.offsets = (head, back, lumbar)
            if (address == moving and key == 0) or now - self._sample_at >= _SAMPLE_INTERVAL_MS:
                self._ripple(seat, notify)
                self._sample_at = now
            self._motion_at = now
        if key == 0:
            if self._motion is not None and self._motion[0] == address:
                self._motion = None
        elif key in _VELOCITY:
            if self._motion != (address, key):
                self._motion_at = self._sample_at = now
            self._motion = (address, key)
        elif key in (0x1001, 0x1002):
            seat = self.seats[address]
            seat.saved[key & 3] = seat.offsets
        elif key in (0x2001, 0x2002):
            seat = self.seats[address]
            if (target := seat.saved.get(key & 3)) is not None and target != seat.offsets:
                # Sample the saved target without modeling autonomous travel timing.
                seat.offsets = target
                self._ripple(seat, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.subscribed = False
            self._motion = None
            return b""
        if action == "subscribe" and uuid == _STATUS:
            self.subscribed = True
            return b""
        if action == "write" and uuid == _NAME and 1 <= len(data) <= 16:
            self.name = data.decode("utf-8")
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError("unexpected Smart Comfort GATT operation")
        if len(data) != 8 or sum(data) % 256 != 255:
            raise ValueError("invalid Smart Comfort frame length or checksum")

        head = data[:3]
        first, second, seat, group = data[3:7]
        if head == b"\xa0\xb1\x56" and data[3:7] == b"\0\0\0\0":
            if self.subscribed:
                notify(_STATUS, _frame(head + b"\x89\x07\x07\x07"))
        elif head == b"\xa0\xb1\x55" and data[3:6] == b"\0\0\0" and group in _SEATS:
            if self.subscribed:
                notify(_STATUS, _frame(head + self.seats[_SEATS[group]].device_fields()))
        elif head == b"\xe5\xfe\x16":
            self._control(first, second, seat, group, now_ms, notify)
        else:
            raise ValueError(f"unknown Smart Comfort query: {data.hex()}")
        return b""

    def _control(self, first: int, mode: int, mask: int, group: int, now: int, notify: Notify) -> None:
        if group in (0x11, 0x12, 0x14):
            # RGB uses all three payload bytes, with the seat mask in the group.
            self.seats[_SEATS[group & 0x0F]].rgb = (mask, mode, first)
            return
        if mask not in _SEATS:
            raise ValueError("Smart Comfort requires one seat mask")
        seat = self.seats[_SEATS[mask]]
        if group == 0x01:
            self._motor(_SEATS[mask], first + 256 * mode, now, notify)
        elif group == 0x08 and mode == 0 and first in (0, 1):
            seat.cup_on = first == 0
        elif group == 0x10 and mode == 1 and first in (0, 1):
            seat.base_on = first == 0
        elif group == 0x04 and mode == 1 and first in (1, 2):
            seat.read_on = first == 1
        elif group == 0x10 and mode == 0 and 4 <= first <= 100:
            seat.base_level = first
        elif group == 0x04 and mode == 0 and 4 <= first <= 100:
            seat.read_level = first
        else:
            raise ValueError("unknown Smart Comfort accessory group, mode or value")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant is not None:
        return None
    # Leave reclining travel after the preceding Home taps for both lease endings.
    return Recipe(SmartComfort(initial_back=9_000), extra={
        "probe:refresh_accessories": {"method": "select_seat", "args": ["0"], "kwargs": {}},
        "probe:select_seat_2": {"method": "select_seat", "args": ["2"], "kwargs": {}},
        "probe:seat_2_head": {"method": "hold_control", "args": ["head_up", 500], "kwargs": {}},
    })
