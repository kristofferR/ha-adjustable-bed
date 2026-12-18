"""Synthetic telemetry encoded with each app's own parser evidence."""

from __future__ import annotations

from dataclasses import dataclass

from . import Notify, Route
from ._keeson_frames import Channel


class AskonaStatus:
    """Askona 5.4.3 V021–V023. One synthetic step travels eight degrees."""

    def __init__(self, model: str) -> None:
        self.model = model
        self.back, self.feet, self.head_massage, self.foot_massage, self.light, self.ticks = {
            "633": (68, 44, 3, 6, True, 4660),
            "180x200": (0, 0, 0, 0, False, 0),
            "element": (100, 36, 1, 3, True, 1),
        }[model]
        self.limit = {"633": (68, 44), "180x200": (64, 22), "element": (100, 36)}[model]
        self.massage_values = tuple(range(7)) if model == "633" else (0, 1, 3, 6)

    def frame(self) -> bytes:
        element = self.model == "element"
        data = bytearray(19 if element else 16)
        data[4], data[6], data[7], data[8] = (
            self.back,
            self.feet,
            self.head_massage,
            self.foot_massage,
        )
        offset = 10 if element else 9
        data[offset : offset + 4] = self.ticks.to_bytes(4, "little")
        data[offset + 4] = 0x40 if self.light else 0
        return bytes(data)

    def apply(self, packet: bytes, key: int | None) -> None:
        if key is None and packet[:3] == b"\xe5\xfe\x17":
            back, feet = int.from_bytes(packet[3:5]), int.from_bytes(packet[5:7])
            if not 0 <= back <= self.limit[0] or not 0 <= feet <= self.limit[1]:
                raise ValueError("Askona target outside this model's angles")
            self.back, self.feet = back, feet
        elif key in (1, 2, 4, 8):
            if self.model != "180x200":
                raise ValueError("Askona model lacks the stepping position route")
            distance = 8 if key in (1, 4) else -8
            if key in (1, 2):
                self.back = max(0, min(self.back + distance, self.limit[0]))
            else:
                self.feet = max(0, min(self.feet + distance, self.limit[1]))
        elif key in (0x1000, 0x2000, 0x4000):
            self.back, self.feet = {
                "633": {0x1000: (21, 37), 0x2000: (46, 24), 0x4000: (60, 34)},
                "180x200": {0x1000: (21, 20), 0x2000: (44, 12), 0x4000: (55, 17)},
                "element": {0x1000: (13, 36), 0x2000: (31, 19), 0x4000: (55, 32)},
            }[self.model][key]
        elif key == 0x20000:
            self.light = not self.light
        elif key == 0x200:
            self.ticks = (self.ticks // 60000 + 1) % 4 * 60000
        elif key == 0x100:
            level = 0 if self.head_massage or self.foot_massage else 1
            self.head_massage = self.foot_massage = level
        elif key in (0x800, 0x800000, 0x400, 0x1000000):
            head = key in (0x800, 0x800000)
            old = self.head_massage if head else self.foot_massage
            step = 1 if key in (0x800, 0x400) else -1
            new = self.massage_values[
                (self.massage_values.index(old) + step) % len(self.massage_values)
            ]
            if head:
                self.head_massage = new
            else:
                self.foot_massage = new


@dataclass
class ComfortStatus:
    light: bool = False
    timer: int = 0
    massage: bool = False
    last_key: int | None = None
    last_ms: int = -1000

    def edge(self, key: int, now_ms: int) -> bool:
        """Synthetic quiet time divides adjacent presses without a release key."""
        pressed = key != self.last_key or now_ms - self.last_ms > 400
        self.last_key, self.last_ms = key, now_ms
        return pressed

    def change(
        self, key: int, *, lamp: int = 0x20000, timer: int = 0x200, power: int = 0x100
    ) -> None:
        if key == lamp:
            self.light = not self.light
        elif key == timer:
            self.timer = (self.timer + 1) % 4
        elif key == power:
            self.massage = not self.massage
        elif key == 0x02000000:
            self.massage = False

    def frame(self, kind: str, wire: Channel) -> bytes | None:
        off = self.timer or 0xFF
        if kind in {"axis", "adjustable_lite", "kingkoil"}:
            data = bytearray(13)
            data[3:5] = (self.timer * 600).to_bytes(2)
            data[12] = self.light
        elif kind == "mmkdt":
            # Member's Mark's MMKDT remote reads only 16-byte replies, with no bulb.
            data = bytearray(16)
            data[3:5] = (self.timer * 600).to_bytes(2)
        elif kind == "junasleep":
            if wire.carrier == "p2":
                data = bytearray(16)
                data[3:5] = (self.timer * 600).to_bytes(2)
                data[12] = self.light
            else:
                data = bytearray(20)
                reverse_hex = f"{self.timer * 600000:08x}"[::-1]
                data[9:13] = bytes.fromhex(reverse_hex)
                data[14] = 0x40 if self.light else 0
        elif kind == "konfurt":
            data = bytearray.fromhex("edfe" + "00" * 14)
            data[7:9] = b"\x05\x04" if self.massage else b"\x00\x00"
            data[13] = 2 if self.light else 0
            data[14] = (0x30 if self.massage else 0) | self.timer
        elif kind == "ergoguest":
            data = bytearray(19)
            data[0], data[14], data[15] = 0xDD, 0x40 if self.light else 0, off
        elif kind in {"enso", "dunlopillo", "titan_enso", "comfortbase", "dynasty_base_a"}:
            data = bytearray(16)
            data[13], data[14] = 0x40 if self.light else 0, off
        elif kind == "jalon":
            if wire.product == "24":
                data = bytearray.fromhex("a50b00" + "00" * 6)
                data[4:6] = (self.timer * 600).to_bytes(2)
                data[6:9] = bytes((1, 3, 6)) if self.massage else bytes(3)
            else:
                data = bytearray.fromhex("edfe" + "00" * 14)
                data[7:9] = bytes((3, 5)) if self.massage else bytes(2)
                data[14] = self.timer
        elif kind == "symphony_sleep":
            if wire.product == "box2":
                data = bytearray(b"\x00\x0b\x00\x00" + bytes((max(0, 2 * self.timer - 1),)))
            else:
                data = bytearray.fromhex("edfe" + "00" * 14)
                data[14] = off
        else:
            return None
        return bytes(data)


class AlarmStatus:
    """Store payload fields independently of the parser and expose supported readback."""

    def __init__(self) -> None:
        self.table = bytes(8)
        self.slots = {0xC0: bytes(7), 0xD0: bytes(7)}

    def write(self, data: bytes) -> bool:
        if data.startswith(b"\xed\x80\x03") and len(data) == 16:
            self.table = data[3:11]
            return True
        if data.startswith((b"\x07\x05", b"\x07\x06")) and len(data) == 9:
            self.slots[0xC0 if data[1] == 5 else 0xD0] = data[2:9]
            return True
        return False

    def report(self, kind: str, wire: Channel, data: bytes, notify: Notify) -> None:
        p1_query = {
            "betterliving2": b"\xe1\x80\x03\x9b",
            "jalon": b"\xe2\x80\x03\x00\x9a",
            "konfurt": b"\xe1\x80\x03\x9b",
            "movita": b"\xe1\x80\x03\x9b",
            "powersbedding": b"\xe1\x80\x03\x9b",
            "symphony_sleep": b"\xe2\x80\x03\x00\x9a",
            "yamada": b"\xe1\x80\x03\x9b",
        }
        if kind == "symphony_sleep" and wire.product == "fallback":
            return
        if (
            p1_query.get(kind) == data
            or kind == "ormatek"
            and wire.product == "okin15"
            and data == b"\x00\xc0"
        ):
            fields = self.table if kind == "yamada" else self.table[:4]
            notify(wire.rx, b"\xed\x80\x03" + fields)
            return
        if kind not in {
            "betterliving2",
            "jalon",
            "ormatek",
            "powersbedding",
            "symphony_sleep",
            "yamada",
        }:
            return
        if data not in (b"\x00\xc0", b"\x00\xd0") or wire.carrier != "p3":
            return
        if data[-1] == 0xD0 and kind not in {"yamada", "ormatek"}:
            return
        fields = self.slots[data[-1]]
        first = 0x00 if kind == "symphony_sleep" else 0xA5
        subcommand = 0x0C if data[-1] == 0xC0 else 0x0D
        third = 0x0E if kind in {"yamada", "ormatek"} else 0x00
        notify(wire.rx, bytes((first, subcommand, third)) + b"\x00" + fields[:6])


class PurpleMotionLight:
    """Purple Premium Plus version and relative duration queries from the guide."""

    def __init__(self) -> None:
        self.enabled = True
        self.half_minutes = 5

    def write(self, data: bytes, notify: Notify, uuid: str) -> None:
        if data == b"\x01\xc0\x00":
            notify(uuid, bytes.fromhex("a50c00000000000000000079"))
        elif data == b"\x00\xb0":
            notify(
                uuid, bytes.fromhex("a50b") + bytes(12) + bytes((self.enabled, self.half_minutes))
            )
        elif data[:2] == b"\x01\x05":
            self.enabled = data[2] == 1
        elif data[:2] == b"\x02\x06":
            delta = data[3] if data[2] else -data[3]
            target = self.half_minutes + delta
            if not 1 <= target <= 20:
                raise ValueError("Purple motion light timer out of range")
            self.half_minutes = target


def manufacturer(route: Route) -> bytes:
    return str(route.receiver_options.get("manufacturer", "")).encode("ascii")
