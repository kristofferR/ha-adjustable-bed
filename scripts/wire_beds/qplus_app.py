"""Q-Plus Adjustable Remote, com.sbi.costco 1.8 (13), corrected E06–E25.

The corrected MX Memory1 pipeline (V06, repair-002) establishes its P2
hold and release queries. Its firmware operation is unknown. Pulse travel,
the initial position, timer cycling and report delivery are synthetic;
their layouts are from E14. The app has no alarm readback or reachable
clock writer. ATT properties and the virtual write latency are fixture choices.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_NUS_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NUS_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

# E09/E10 screen masks. Common P1 keys include the opaque read and reset holds.
_P1_KEYS = {1, 2, 4, 8, 0x100, 0x1000, 0x2000, 0x8000000, 0x8001000}
_P1_MASSAGE = {0x400, 0x800}
_P1_H_M1 = {0x4000, 0x8000, 0x20000, 0x400000}
_KEYS = {
    "H": _P1_KEYS
    | _P1_MASSAGE
    | _P1_H_M1
    | {
        0x10,
        0x20,
        0x40,
        0x80,
        0x80000,
        0x100000,
        0x200000,
    },
    "M1": _P1_KEYS | _P1_MASSAGE | _P1_H_M1,
    "M2": _P1_KEYS | _P1_MASSAGE | {0x10, 0x20, 0x4000, 0x8000},
    "M3": _P1_KEYS,
    "MX": {1, 2, 4, 8, 0x10, 0x20, 0x200, 0x400, 0x800, 0x1000, 0x4000, 0x8000, 0x10000, 0x8000000},
}
_AXES = {1: (0, 1), 2: (0, -1), 4: (1, 1), 8: (1, -1)}
_MX_HELD = {*_AXES, 0x10, 0x20, 0x8000, 0x10000}
_SIDES = {"both": 0, "side_a": 1, "side_b": 2}
_DISMISS = bytes.fromhex("e180049a")  # V13
_QUERY = bytes.fromhex("00b0")  # V07 and the repaired Memory1 release
_WEEKLY = bytes.fromhex("ed8003")
_DELAY = bytes.fromhex("ed8002")
_HOLD_DETAIL = "Choose a control this bed offers and a duration of up to 60 seconds"
_ABSENT_HOLDS = {
    "mx_memory1": {"H", "M1", "M2", "M3"},
    "tilt_up": {"M1", "M3"},
    "lumbar_up": {"M1", "M2", "M3", "MX"},
}


class QPlus:
    """One selected GATT session with product-specific input and feedback."""

    def __init__(self, product: str, side: int, tx: str, rx: str) -> None:
        if product not in _KEYS:
            raise ValueError(f"unknown Q-Plus product {product!r}")
        self.product = product
        self.side = side
        self.tx, self.rx = tx, rx
        self.subscribed = False
        self.initialized = False
        self.pulses = [327, 570]  # E11 pulse-table entries at one degree.
        self.motion = 0
        self.last_ms = 0
        self.last_report_ms = 0
        self.reported_pulses: tuple[int, int] | None = None
        self.held_mask = 0
        self.last_refresh_ms = 0
        self.timer_position = 0
        self.reported_timer: int | None = None
        self.alarms: dict[bytes, tuple[bytes, ...]] = {}
        self.name = b""
        self.dismissals = 0

    def _advance(self, now_ms: int) -> None:
        elapsed = now_ms - self.last_ms
        self.last_ms = now_ms
        if self.product == "MX":
            if now_ms - self.last_refresh_ms > 180:
                self.held_mask = 0  # Synthetic refresh expiry before any release query.
        elif self.motion in _AXES:
            axis, direction = _AXES[self.motion]
            limit = (20413, 8718)[axis]  # E11 end of the head/foot pulse tables.
            self.pulses[axis] = min(limit, max(0, self.pulses[axis] + elapsed * 4 * direction))
        elif self.motion == 0x8000000:
            self.pulses = [max(0, pulse - elapsed * 4) for pulse in self.pulses]
            if not any(self.pulses):
                self.motion = 0

    def _position_report(self, now_ms: int, notify: Notify) -> None:
        # E14's normal 16-byte parser, using the V14 pulse fields and retaining
        # zero for unspecified flags. Positions accrue only while travel runs.
        head, foot = self.pulses
        if (head, foot) == self.reported_pulses:
            return
        frame = bytearray(16)
        frame[3:5] = head.to_bytes(2, "little")
        frame[5:7] = foot.to_bytes(2, "little")
        frame[14] = 255  # No massage timer selected.
        notify(self.rx, bytes(frame))
        self.reported_pulses = head, foot
        self.last_report_ms = now_ms

    def _alarm(self, data: bytes) -> None:
        if len(data) != 16:
            raise ValueError("Q-Plus alarm table must be 16 bytes")
        table = data[:3]
        rows = []
        for offset in (3, 7, 11):
            row = data[offset : offset + 4]
            hour, minute, field, wake = row
            if not any(row):
                if any(data[offset:15]):
                    raise ValueError("Q-Plus alarm table has a hole")
                break
            if hour > 23 or minute > 59 or wake not in (0, 16):
                raise ValueError("Q-Plus alarm record fields")
            if field < 0x81 if table == _WEEKLY else field > 59:
                raise ValueError("Q-Plus weekday marker or delay seconds")
            rows.append(row)
        self.alarms[table] = tuple(rows)

    def _mask(self, data: bytes) -> int:
        if self.product == "MX":
            if data[:2] != b"\x04\x02" or len(data) != 6:
                raise ValueError("Q-Plus MX needs a six-byte P2 frame")
            mask = int.from_bytes(data[2:], "big")
            if not mask:
                raise ValueError("Q-Plus MX release stops refresh and queries, without a zero mask")
            return mask
        if self.side:
            if len(data) != 9 or data[:3] != b"\xe6\xfe\x16" or data[7] != self.side:
                raise ValueError("Q-Plus incorrect A/B selector")
        elif len(data) != 8 or data[:3] != b"\xe5\xfe\x16":
            raise ValueError("Q-Plus Both needs the eight-byte P1 frame")
        return int.from_bytes(data[3:7], "little")

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "before":
            return b""
        if action == "subscribe" and uuid == self.rx:
            self.subscribed = True
            return b""
        if action == "disconnect":
            self.subscribed = self.initialized = False
            self.motion = self.held_mask = 0
            self.reported_timer = self.reported_pulses = None
            return b""
        if action != "write" or uuid != self.tx or not self.subscribed:
            raise ValueError("Q-Plus requires the selected characteristic and a subscription")

        auxiliary = data.startswith((b"\xef\x02", b"\xed\x80", b"\xe1\x80"))
        if auxiliary and not self.initialized:
            raise ValueError("Q-Plus auxiliary writes require initialization")
        if auxiliary or self.product != "MX":
            if sum(data) & 0xFF != 0xFF:
                raise ValueError("Q-Plus complement checksum")
        self._advance(now_ms)
        if data[:3] in (_WEEKLY, _DELAY):
            self._alarm(data)
        elif data.startswith(b"\xef\x02") and len(data) == 18:
            self.name = data[2:17].rstrip(b"\0")
        elif data == _DISMISS:
            self.dismissals += 1
        elif data == _QUERY and self.product == "MX":
            self.initialized = True
            # E14/V15 timer-seconds branch. Query-triggered delivery is synthetic.
            if self.timer_position != self.reported_timer:
                frame = bytearray(16)
                frame[:3] = b"\xa5\x0b\x0d"
                frame[3:5] = (self.timer_position * 600).to_bytes(2, "big")
                notify(self.rx, bytes(frame))
                self.reported_timer = self.timer_position
        else:
            mask = self._mask(data)
            if mask and (not self.initialized or mask not in _KEYS[self.product]):
                raise ValueError(f"Q-Plus {self.product} cannot use mask {mask:08x} here")
            self.initialized = True
            if mask == 0x200:
                self.timer_position = (self.timer_position + 1) % 4
            if self.product == "MX" and mask in _MX_HELD:
                self.held_mask = mask
                self.last_refresh_ms = now_ms
            if self.product != "MX" and (mask in _AXES or mask in (0, 0x8000000)):
                self.motion = mask
            if self.product != "MX" and (not mask or now_ms - self.last_report_ms >= 260):
                self._position_report(now_ms, notify)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name == "sync_clock"
            and (error, detail)
            == (
                "ValueError",
                "This bed has no clock",
            )
        ):
            return "E15: no app caller posts the private initTime handler."
        control = name.removeprefix("reject:")
        if (
            declared
            and name == f"reject:{control}"
            and self.product in _ABSENT_HOLDS.get(control, ())
            and (error, detail) == ("ValueError", _HOLD_DETAIL)
        ):
            return f"E09/E10: the {self.product} screen has no {control} hold."
        return None


def build(route: Route) -> Recipe:
    product = str(route.entry_data.get("product_type", "M2"))
    side = _SIDES[route.variant or "both"]
    # E06: independent last-match selection in discovery order, even across
    # services or with both UUID families present.
    chars = [uuid for group in route.layout["services"].values() for uuid in group]
    tx = next(uuid for uuid in reversed(chars) if uuid in (_FFE_TX, _NUS_TX))
    rx = next(uuid for uuid in reversed(chars) if uuid in (_FFE_RX, _NUS_RX))
    extra = {}
    for label, fields in (
        (
            "weekly",
            {"enabled": True, "hour": 7, "minute": 30, "weekdays": list(range(7)), "massage": True},
        ),  # Corrected V11/17, including the leading weekday bit.
        ("one_time", {"enabled": True, "hour": 7, "minute": 30, "massage": True}),
        ("disable", {"enabled": False}),
    ):
        extra[f"alarm:{label}"] = method(
            "configure_alarm",
            {
                "alarm": {
                    "reference_time": "local_start",
                    "record_identity": None,
                    "weekdays": [],
                    **fields,
                }
            },
        )
    for key, products in _ABSENT_HOLDS.items():
        if product in products:
            extra[f"reject:{key}"] = method("hold_control", key, 500)
    if product == "MX":
        # E10 lists this one-shot, but the integration has no MX Zero gravity control.
        extra["mx:zero_g"] = method("preset_zero_g")
    return Recipe(
        QPlus(product, side, tx, rx),
        extra=extra,
        lease_control="mx_memory1" if product == "MX" else "head_up",
        renew=(1300, 700),
    )
