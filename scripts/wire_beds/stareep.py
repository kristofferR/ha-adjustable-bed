"""Stareep R3 and S3, 1.1.0 (two December 5 addenda) and 1.0.6 audit correction.

Both reports are partial. This simulates the tested FI and MI exchanges,
not other app branches. Initial sensor values, echo and fragmentation are
synthetic. MI motor-model status is a presence report, never an angle.
"""

from __future__ import annotations

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from . import Notify, Recipe, Route


def _crc(data: bytes) -> bytes:
    crc = 0xFFFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc.to_bytes(2, "little")


def _fi(body: bytes) -> bytes:
    data = bytes.fromhex("ffffffff") + body
    return data + (_crc(data) if body.startswith(b"\x05\x00") else (sum(data) & 65535).to_bytes(2, "little"))


def _mi_frame(*items: bytes) -> bytes:
    payload = b"".join(bytes([len(item) + 1]) + item for item in items)
    message = bytes([len(payload) + 1]) + payload
    pad = 16 - len(message) % 16
    cipher = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB()).encryptor()
    encrypted = cipher.update(message + bytes([pad]) * pad) + cipher.finalize()
    frame = bytes((0xAA, 0x10, 5 + len(encrypted))) + encrypted
    return frame + _crc(frame)


def _mi_items(frame: bytes) -> list[bytes]:
    if frame[:2] != b"\xaa\x10" or frame[2] != len(frame) or _crc(frame[:-2]) != frame[-2:]:
        raise ValueError(f"invalid MI header or CRC {frame.hex()}")
    cipher = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB()).decryptor()
    body = frame[3:-2]
    raw = cipher.update(bytes(-len(body) % 16) + body) + cipher.finalize()
    pad = raw[-1]
    if not 1 <= pad <= 16 or raw[-pad:] != bytes([pad]) * pad or raw[0] != len(raw) - pad:
        raise ValueError("invalid MI message")
    items = []
    i = 1
    while i < raw[0]:
        size = raw[i]
        if size < 2 or i + size > raw[0]:
            raise ValueError("invalid MI item")
        items.append(raw[i + 1:i + size])
        i += size
    return items


def _merge(old: bytes | bytearray, new: bytes) -> bytes:
    return bytes(x if y == 255 else y for x, y in zip(old, new, strict=True))


class Stareep:
    def __init__(self, route: Route) -> None:
        self.model = route.variant or "mi20"
        props = route.layout["properties"]
        pairs = []
        for chars in route.layout["services"].values():
            tx = [c for c in chars if {"write", "write-without-response"}.intersection(props[c])]
            rx = [c for c in chars if "notify" in props[c]]
            if tx and rx:
                pairs.append((tx[0], rx[0]))
        self.write, self.receive = pairs[-1]
        self.lamp = 5
        self.lock = 0x0A
        self.snore = bytes.fromhex("020011000000")
        self.sensor = 1
        self.rate = 1
        self.sleep_massage = 0
        self.massage = [2, 1, 0, 0]
        self.motion = bytes(4)
        self.clock = self.alarm = b""
        self.scene = b""
        self.angles: dict[int, int] = {}
        self.cradle = bytes.fromhex("010c0a6419010c04")
        self.climate = bytearray.fromhex("0100010a010e00f000fc030000000100")
        self.adjust = bytes([1, 2])

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        absent = {"memory_recall_1": "memory positions", "memory_program_1": "memory programming"}
        if self.model not in {"fi12", "fi21"}:
            absent["massage_off"] = "massage"
        if self.model in {"mi20", "mi70"}:
            absent.update(lights_on="night light", lights_off="night light")
        if self.model == "mi70":
            absent.update(preset_flat="raw or repeated commands", preset_zero_g="raw or repeated commands")
        axes = [] if self.model == "fi21" else ["head"]
        if self.model == "mi70":
            axes.extend(("back", "legs", "feet"))
        for axis in axes:
            absent[axis + "_stop"] = "this motor"
            for direction in ("up", "down"):
                absent[f"{axis}_{direction}"] = "this movement or hold duration"
        if name in absent and detail == f"Contract Test Bed does not support {absent[name]}.":
            return f"{self.model.upper()} has no {name} action on this route"
        return None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid != self.receive:
            raise ValueError("wrong Stareep notification route")
        if action != "write":
            return b""
        if uuid != self.write:
            raise ValueError("wrong Stareep write route")
        if self.model.startswith("fi"):
            body = data[4:-2]
            if data != _fi(body):
                raise ValueError(f"invalid FI checksum {data.hex()}")
            if packet := self._fi_reply(body):
                notify(self.receive, packet)
        else:
            for item in _mi_items(data):
                if packet := self._mi_reply(item[0], item[1:]):
                    notify(self.receive, packet[:3])
                    notify(self.receive, packet[3:])
        return b""

    def _mi_reply(self, op: int, args: bytes) -> bytes:
        if self.model == "mi70":
            if op == 0xE0:
                self.climate[:2] = _merge(self.climate[:2], args)
            elif op == 0xE1:
                start = 4 + 4 * args[0]
                self.climate[start:start + 2] = args[1:]
            elif op == 0xF0:
                self.adjust = _merge(self.adjust, args)
            elif op != 0x35:
                raise ValueError(f"unknown thermal command {op:x}")
            return _mi_frame(b"\xe7" + self.climate, b"\xf0" + self.adjust)
        if op == 0x35:
            status = bytes.fromhex("5301010000")
            if self.model == "mi30":
                return _mi_frame(status, b"\xa9" + self.cradle)
            return _mi_frame(status)
        if op == 0x92:
            self.motion = _merge(self.motion, args)
        elif op == 0xA9:
            self.cradle = _merge(self.cradle, args)
            return _mi_frame(b"\xa9" + self.cradle)
        elif op == 0xAC:
            self.lamp = args[1] if args[0] else 0
        elif op == 0x18:
            self.angles = dict(enumerate(args[:4]))
        elif op in {0x53, 0x68, 0x69}:
            self.scene = bytes([op]) + args
        elif op != 0x34:
            raise ValueError(f"unknown MI command {op:x}")
        return b""

    def _fi_reply(self, body: bytes) -> bytes:
        if body[:2] == b"\x05\x00":
            return self._device(*body[2:])
        op = body[2]
        if op == 0xF1:
            version = (1, 6, 14) if self.model == "fi21" else (4, 0, 12)
            return bytes.fromhex("ffffffff0101") + bytes(7) + bytes(version)
        if op == 0x2C:
            if body[4] == 0:
                self.snore = body[5:]
            else:
                return _fi(bytes.fromhex("01002c11ff") + self.snore)
        elif op == 0x39:
            self.sensor = body[5]
        elif op == 0x3A:
            return _fi(body[:5] + bytes([self.sensor]))
        elif op in {0x1A, 0x1D}:
            if body[4] == 0x6F:
                if op == 0x1A:
                    self.sleep_massage = body[6]
                else:
                    self.rate = body[6]
            value = self.sleep_massage if op == 0x1A else self.rate
            return _fi(body[:6] + bytes([value]) + body[7:])
        elif op == 0x1C:
            return _fi(body[:5] + bytes(self.massage) + bytes(5))
        elif op == 0x16:
            self.angles[body[5]] = body[6]
        elif op == 1:
            self.clock = body[4:]
        elif op == 2:
            self.alarm = body[4:]
        else:
            raise ValueError(f"unknown FI command {op:x}")
        return b""

    def _device(self, action: int, value: int, op: int) -> bytes:
        if op in {0x23, 0x4B}:
            if action == 0:
                self.lamp = value if op == 0x23 else 0
            return _fi(bytes([5, 0, 1, self.lamp, 0x23]))
        if op == 0x0C:
            if value != 0x0F:
                self.lock = value
            return _fi(bytes([5, 0, 5, self.lock, 0x0C]))
        if 0x19 <= op <= 0x1B:
            return _fi(bytes([5, 0, 6, 0, op]))
        if 0x4F <= op <= 0x56:
            zone, level = divmod(op - 0x4F, 4)
            self.massage[zone] = level
        elif 0x57 <= op <= 0x5A:
            self.massage[2] = op - 0x57
        elif 0x16 <= op <= 0x18:
            self.massage[3] = op - 0x16
        elif op in {0, 1, 2, 3, 4, 6, 7, 13, 14} and value == 0:
            self.motion = bytes([op])
        else:
            self.scene = bytes([value, op])
        return b""


def build(route: Route) -> Recipe:
    extra = {}
    if route.variant in {"fi12", "fi21"}:
        for zone in ("back", "leg"):
            prefix = f"stareep_{zone}_massage"
            extra[f"probe:active_{zone}"] = {"steps": [
                {"entity": "switch", "key": prefix, "value": True},
                {"entity": "select", "key": prefix + "_timer", "value": "20"},
                {"entity": "number", "key": prefix + "_frequency", "value": 4},
            ]}
    return Recipe(Stareep(route), blocked_hold=route.variant == "mi70", extra=extra)
