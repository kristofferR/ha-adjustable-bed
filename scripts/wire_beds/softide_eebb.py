"""Luxury 2.0 Remote 1.0 (corrected report), Softide BLE H 1.4 and BLE M 1.3.

The three P1 reports specify FFF1 presence, FFF2 timer parsing and FFF6
submission. Their timer vectors supply the only incoming frame shapes here.
The service layout, ATT write mode, initial state, timer sampling at command
boundaries and a two-tick motion watchdog are synthetic. There is no position
report or separate clock or alarm.
"""

from dataclasses import dataclass
from datetime import datetime
from functools import reduce
from operator import xor

from . import Notify, Recipe, Route

BED_TYPES = ("luxury_20_remote", "softide_ble_h", "softide_ble_m")

_STATUS = "0000fff2-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff6-0000-1000-8000-00805f9b34fb"
_BASIC_MOTORS = frozenset(bytes.fromhex("07 10 09 12"))
_EXTRA_MOTORS = frozenset(bytes.fromhex("71 72 73 74"))
_PRESETS = frozenset(bytes.fromhex("04 06 08 11"))
_TIMERS = {0x13: 1, 0x14: 2, 0x15: 3, 0x18: 0xFF}
_HEAD_LEVELS = bytes.fromhex("29 19 1a 1b 1c 1d 1e 1f")
_FOOT_LEVELS = bytes.fromhex("28 20 21 5f 60 24 25 63")
_WATCHDOG_MS = 2 * 190


@dataclass
class SoftideReceiver:
    side: int
    motors: frozenset[int]
    can_rename: bool
    moving: int | None = None
    motion_until: int = 0
    preset: int | None = None
    light: bool = False
    head_level: int = 0
    foot_level: int = 0
    timer: int = 0xFF
    reported_timer: int | None = None
    name: bytes | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if now_ms >= self.motion_until:
            self.moving = None
        subscribed = action == "subscribe" and uuid == _STATUS
        if subscribed or action == "before":
            # Sample the latest timer state as unsolicited FFF2 input.
            if subscribed or self.timer != self.reported_timer:
                notify(_STATUS, bytes(14) + bytes((self.timer, 0)))
                self.reported_timer = self.timer
        elif action == "disconnect":
            self.moving = self.reported_timer = None
        elif action == "write" and uuid == _WRITE:
            self._accept_write(data, now_ms)
        else:
            raise ValueError(f"unexpected Softide GATT operation: {action} {uuid}")
        return b""

    def _accept_write(self, data: bytes, now_ms: int) -> None:
        if data.startswith(b"\xef\x02"):
            name = data[2:-1].rstrip(b"\0")
            if not self.can_rename or len(data) != 18 or not 1 <= len(name) <= 14 or 0 in name:
                raise ValueError("unexpected Softide rename")
            if (sum(data) & 255) != 255:
                raise ValueError("invalid Softide name checksum")
            self.name = name
            return

        if (
            len(data) != 28
            or data[:2] != b"\xee\xbb"
            or data[4:7] != bytes(3)
            or data[13:25] != b"\xff" * 5 + bytes(7)
        ):
            raise ValueError("invalid Softide control framing")
        if data[25:] != bytes((sum(data[:25]) & 255, 255, reduce(xor, data[:26]))):
            raise ValueError("invalid Softide control checksum")
        if data[2] != self.side:
            raise ValueError(f"unexpected Softide selector {data[2]} for route {self.side}")
        year, month, day, hour, minute, second = data[7:13]
        datetime(2000 + year, month, day, hour, minute, second)
        key = data[3]
        if key in self.motors:
            self.moving, self.motion_until = key, now_ms + _WATCHDOG_MS
        elif key in _PRESETS:
            self.preset = key
        elif key in _TIMERS:
            self.timer = _TIMERS[key]
            if key == 0x18:
                self.head_level = self.foot_level = 0
        elif key in _HEAD_LEVELS:
            self.head_level = _HEAD_LEVELS.index(key)
        elif key in _FOOT_LEVELS:
            self.foot_level = _FOOT_LEVELS.index(key)
        elif key in (0x75, 0x76):
            self.light = key == 0x75
        elif key != 0:  # The massage boundaries send 00, with unknown physical effect.
            raise ValueError(f"unexpected Softide control key {key:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES:
        return None
    luxury = route.bed_type == "luxury_20_remote"
    # Luxury persists title-case labels but compares uppercase internal names.
    side = 1 if luxury else {"right": 2, "both": 3}.get(route.entry_data.get("softide_bed_side"), 1)
    motors = _BASIC_MOTORS if route.bed_type == "softide_ble_m" else _BASIC_MOTORS | _EXTRA_MOTORS
    return Recipe(
        SoftideReceiver(side, motors, not luxury),
        startup=("settle_notifications",),
        renew=(1100, 900),
    )
