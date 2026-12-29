"""Q-Plus Adjustable Remote, com.sbi.costco 1.9 (15).

The direct BLE frames and release paths also apply to 1.8. Memory 1 is an opaque key.
Service grouping, ATT modes, link loss, pulse travel, refresh expiry, timer
cycling and the choice and timing of notifications are synthetic. The parser
handles pulse reports even though the app's Angle screen is unreachable.
There is no alarm readback or reachable clock setter.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, steps

from . import Notify, Recipe, Route

_FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_NUS_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NUS_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_SIDES = {"both": 0, "side_a": 1, "side_b": 2}
_QUERY = bytes.fromhex("00b0")  # V07

# E09/E10: the same mask can be a tap or a hold on different screens.
_AXES = {1: (0, 1), 2: (0, -1), 4: (1, 1), 8: (1, -1)}
_P1_HOLDS = {*_AXES, 0x2000, 0x8001000}
_HELD = {
    "H": _P1_HOLDS | {0x10, 0x20, 0x40, 0x80, 0x4000, 0x8000},
    "M1": _P1_HOLDS | {0x4000, 0x8000},
    "M2": _P1_HOLDS | {0x10, 0x20, 0x4000},
    "M3": _P1_HOLDS,
    "MX": {*_AXES, 0x10, 0x20, 0x8000, 0x10000},
}
_P1_TAPS = {0x100, 0x1000, 0x8000000}
_MASSAGE = {0x400, 0x800}
_TAPS = {
    "H": _P1_TAPS | _MASSAGE | {0x20000, 0x400000, 0x80000, 0x100000, 0x200000},
    "M1": _P1_TAPS | _MASSAGE | {0x20000, 0x400000},
    "M2": _P1_TAPS | _MASSAGE | {0x8000},
    "M3": _P1_TAPS,
    "MX": _MASSAGE | {0x200, 0x1000, 0x4000, 0x8000000},
}
_HOLD_PROBES = {"mx_memory1": 0x10000, "tilt_up": 0x10, "lumbar_up": 0x40}


class QPlus:
    """One selected link. P1 releases with a zero, MX stops refreshing."""

    loss_deadline_ms = 7

    def __init__(
        self, product: str, side: int, tx: str, rx: str, *, readers: tuple[str, ...] = ()
    ) -> None:
        self.product, self.side = product, side
        self.tx, self.rx = tx, rx
        self.mx = product == "MX"
        self.readers = readers or (rx,)
        self.subscribed: set[str] = set()
        self.initialized = False
        self.lost_link = False
        self.held = 0
        self.last_ms = 0
        self.pulses = [327, 570]  # V14, one degree on each table.
        self.last_report_ms = 0
        self.reported_pulses: tuple[int, int] | None = None
        self.timer = 0
        self.reported_timer: int | None = None
        self.tables: dict[int, tuple[bytes, ...]] = {}
        self.name = b""

    def _position(self, now_ms: int, notify: Notify) -> None:
        head, foot = self.pulses
        if (head, foot) == self.reported_pulses:
            return
        # V14 and V25. A and B do not name physical sides in the parser.
        frame = bytearray(19 if self.side else 16)
        frame[3:5] = head.to_bytes(2, "little")
        frame[5:7] = foot.to_bytes(2, "little")
        if self.side:
            if self.reported_pulses is None:
                frame[16] = 2  # The second-only packet must be ignored for both selectors.
                notify(self.rx, bytes(frame))
            frame[15:17] = b"\xff\x01"
        else:
            frame[13:15] = b"\x03\xff"
        notify(self.rx, bytes(frame))
        self.reported_pulses = head, foot
        self.last_report_ms = now_ms

    def _p1(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.side:
            if len(data) != 9 or data[:3] != b"\xe6\xfe\x16" or data[7] != self.side:
                raise ValueError("Q-Plus incorrect A/B selector")
        elif len(data) != 8 or data[:3] != b"\xe5\xfe\x16":
            raise ValueError("Q-Plus Both needs the eight-byte P1 frame")
        mask = int.from_bytes(data[3:7], "little")
        if mask and (not self.initialized or self.held not in (0, mask)):
            raise ValueError("Q-Plus P1 missing initial zero or release")
        if mask and mask not in _HELD[self.product] and mask not in _TAPS[self.product]:
            raise ValueError(f"Q-Plus key unavailable on {self.product}")
        if self.held in _AXES:
            axis, direction = _AXES[self.held]
            limit = (20413, 8718)[axis]  # Last entries in the report's pulse tables.
            pulse = self.pulses[axis] + (now_ms - self.last_ms) * 4 * direction
            self.pulses[axis] = min(limit, max(0, pulse))
        if mask == 0x8000000:  # Synthetic completion of Flat.
            self.pulses = [0, 0]
        self.last_ms = now_ms
        self.held = mask if mask in _HELD[self.product] else 0
        self.initialized = True
        if not self.held or now_ms - self.last_report_ms >= 300:
            self._position(now_ms, notify)

    def _p2(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if now_ms - self.last_ms > 180:  # Synthetic expiry before the first release query.
            self.held = 0
        if data == _QUERY:
            self.initialized = True
            if self.timer != self.reported_timer:
                # E14, V15/V24. Prefix takes priority over the ordinary bit-5 filter.
                frame = bytearray(16)
                frame[:3] = b"\xa5\x0b\x0d"
                frame[3:5] = (self.timer * 600).to_bytes(2, "big")
                frame[13] = 0x20
                notify(self.rx, bytes(frame))
                self.reported_timer = self.timer
            return
        if not self.initialized or data[:2] != b"\x04\x02" or len(data) != 6:
            raise ValueError("Q-Plus MX needs initialization and a six-byte P2 frame")
        mask = int.from_bytes(data[2:], "big")
        if mask not in _HELD["MX"] and mask not in _TAPS["MX"]:
            raise ValueError("Q-Plus MX has no such key or zero-mask release")
        if mask == 0x200:
            self.timer = (self.timer + 1) % 4
        self.held = mask if mask in _HELD["MX"] else 0
        self.last_ms = now_ms

    def _alarm(self, data: bytes) -> None:
        if len(data) != 16:
            raise ValueError("Q-Plus alarm table must be 16 bytes")
        rows = []
        for offset in (3, 7, 11):
            row = data[offset : offset + 4]
            if not any(row):
                if any(data[offset:15]):
                    raise ValueError("Q-Plus alarm table has a hole")
                break
            hour, minute, field, wake = row
            if data[2] == 3:
                valid = hour < 24 and minute < 60 and field >= 0x81
            else:
                # V29/V30: Java's same-day subtraction can also yield negative fields.
                h, m, s = memoryview(row[:3]).cast("b")
                valid = (
                    abs(h) < 24
                    and abs(m) < 60
                    and abs(s) < 60
                    and not min(h, m, s) < 0 < max(h, m, s)
                )
            if not valid or wake not in (0, 16):
                raise ValueError("Q-Plus invalid alarm record")
            rows.append(row)
        self.tables[data[2]] = tuple(rows)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if not self.initialized or self.held:
                raise ValueError("Q-Plus missing initialization or release")
        elif action == "subscribe" and uuid in self.readers and uuid not in self.subscribed:
            self.subscribed.add(uuid)
        elif action == "disconnect":
            self.lost_link = self.initialized
            self.subscribed.clear()
            self.initialized = False
            self.held = 0
            self.reported_timer = self.reported_pulses = None
        elif action != "write" or uuid != self.tx or self.rx not in self.subscribed:
            raise ValueError("Q-Plus requires the selected characteristic and a subscription")
        elif self.mx and (data == _QUERY or data.startswith(b"\x04\x02")):
            self._p2(data, now_ms, notify)
        elif sum(data) & 255 != 255:
            raise ValueError("Q-Plus complement checksum")
        elif self.initialized and data[:3] in (b"\xed\x80\x03", b"\xed\x80\x02"):
            self._alarm(data)
        elif self.initialized and data.startswith(b"\xef\x02") and len(data) == 18:
            self.name = data[2:17].rstrip(b"\0")
        elif self.initialized and data == b"\xe1\x80\x04\x9a":  # V13 dismissal, no ACK.
            pass
        elif self.mx:
            raise ValueError("Q-Plus unexpected MX write")
        else:
            self._p1(data, now_ms, notify)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and (name, error, detail) == (
            "sync_clock",
            "ValueError",
            "This bed has no clock",
        ):
            return "E15: no app caller posts the private initTime handler."
        if not declared:
            return None
        if (
            self.mx
            and self.lost_link
            and (name, error, detail)
            == (
                "fault:link_loss",
                "ConnectionError",
                "GATT link lost during write",
            )
        ):
            return "The injected link loss interrupted the first MX Memory 1 write."
        if (
            self.mx
            and len(self.tables.get(3, ())) == 3
            and (name, error, detail)
            == (
                "alarm:overflow",
                "ValueError",
                "Each alarm table supports at most 3 enabled records",
            )
        ):
            return "E20/V20: the recurring table is full. A fourth enabled row cannot be sent."
        control = name.removeprefix("reject:")
        if (
            name.startswith("reject:")
            and control in _HOLD_PROBES
            and _HOLD_PROBES[control] not in _HELD[self.product]
            and error == "ValueError"
            and detail == "Choose a control this bed offers and a duration of up to 60 seconds"
        ):
            return f"E09/E10: the {self.product} screen has no {control} hold."
        return None


def _alarm(
    slot: int,
    hour: int,
    minute: int,
    days: tuple[int, ...],
    *,
    wake: bool = True,
    enabled: bool = True,
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "slot": slot,
                "weekdays": list(days),
                "massage": wake,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    product = str(route.entry_data.get("product_type", "M2"))
    side = _SIDES.get(route.variant or "both")
    if route.bed_type != "qplus_app" or product not in _HELD or side is None:
        return None
    # E06: independent last-match selection, regardless of service or style.
    chars = [uuid for group in route.layout.get("services", {}).values() for uuid in group]
    tx = next((uuid for uuid in reversed(chars) if uuid in (_FFE_TX, _NUS_TX)), None)
    rx = next((uuid for uuid in reversed(chars) if uuid in (_FFE_RX, _NUS_RX)), None)
    if tx is None or rx is None:
        return None
    readers = tuple(uuid for uuid in chars if uuid in (_FFE_RX, _NUS_RX))
    bed = QPlus(product, side, tx, rx, readers=readers)
    weekly = _alarm(1, 7, 30, tuple(range(7)))
    extra = {
        "alarm:weekly": weekly,
        "alarm:one_time": _alarm(1, 7, 30, ()),
        "alarm:disable": _alarm(1, 0, 0, (), enabled=False, wake=False),
    }
    for key, mask in _HOLD_PROBES.items():
        if mask not in _HELD[product]:
            extra[f"reject:{key}"] = method("hold_control", key, 500)
    if bed.mx:
        extra.update(
            {
                "rename:ascii": method("rename_device", "BED-A"),  # V10
                "rename:utf8": method("rename_device", "é"),  # V26 assumes UTF-8.
                "rename:trimmed": method("rename_device", " BED-A "),
                "alarm:repeat": weekly,
                "alarm:sunday": _alarm(2, 8, 0, (6,), wake=False),
                "alarm:three": _alarm(3, 9, 15, (0, 2, 4)),  # V19
                "alarm:overflow": _alarm(4, 10, 0, (1,)),
                "alarm:reorder_weekly": _alarm(1, 10, 0, tuple(range(7))),
                "alarm:later_slot": _alarm(5, 14, 0, ()),
                "alarm:earlier_slot": _alarm(6, 9, 0, (), wake=False),
                "fault:link_loss": method("hold_control", "mx_memory1", 500),
                "after_reconnect:hold": method("hold_control", "mx_memory1", 500),
            }
        )
    extra["stop:after_recall"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(
        bed,
        extra=extra,
        lease_control="mx_memory1" if bed.mx else "head_up",
        renew=(1200, 800),
        loss_after_ms=3 if bed.mx else None,
    )
