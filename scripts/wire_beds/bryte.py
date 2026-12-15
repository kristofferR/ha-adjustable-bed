"""Bryte Balance 3.3.5 (251). Synthetic devices following the two signed session routes."""

from __future__ import annotations

import hashlib
import struct

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

_V3 = "00001234-0000-1000-8000-00805f9b34fb"
_V4 = "0000681e-0000-1000-8000-00805f9b34fb"
_SERIAL = b"11223344556677"
_BASE_PROBES = {
    f"{axis}_{direction}"
    for axis in ("head", "back", "legs", "feet")
    for direction in ("up", "down", "stop")
} | {"preset_flat", "memory_recall_1", "memory_program_1"}


def _text(text: bytes) -> bytes:
    return len(text).to_bytes(4) + text


def packets(op: int, tx: int, data: bytes) -> list[bytes]:
    head = bytes((op, tx))
    rows = [head + b"\x02" + len(data).to_bytes(4) + bytes(13)]
    while len(data) > 16:
        rows.append(head + b"\x00" + data[:17])
        data = data[17:]
    rows.append(head + b"\x01\x00" + data.ljust(16, b"\x00"))
    return rows


class Mattress:
    def __init__(self, route: Route) -> None:
        services = route.layout["services"]
        self.modern = _V4 in services
        self.writer, self.reply, self.broadcast, self.channel = services[
            _V4 if self.modern else _V3
        ]
        info = next(chars for key, chars in services.items() if key not in (_V3, _V4))
        values = [route.entry_data["product_type"].encode(), _SERIAL]
        if not self.modern:
            values.append(b"Bryte")
        self.reads = dict(
            zip(info, [*values, b"3.8.0", b"4.0" if self.modern else b"3.9"], strict=True)
        )
        self.startup = [74, 75, 42, 50] if self.modern else [68, 42, 50]
        self.target = self.reply
        self.active = b""
        self.sent: list[tuple[int, bytes]] = []
        self.environment = b"prod"
        self.reachable = False
        self.package = b"premium"
        self.proof = b""
        self.mode = 2
        self.auth_result = 1
        self._length: int | None = None
        self._body = bytearray()
        self._next_tx = 1

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "read":
            return self.reads[uuid]
        if action == "subscribe" and uuid == self.channel:
            self.target = self.channel
        if action != "write":
            return b""
        if uuid != self.writer or len(data) != 20 or data[1] != self._next_tx:
            raise ValueError("wrong writer, transaction or fragment size")
        op, tx, kind = data[:3]
        if kind == 2:
            self._length = int.from_bytes(data[3:7])
            return b""
        if kind == 0:
            self._body.extend(data[3:])
            return b""
        if kind != 1 or data[3]:
            raise ValueError("expected a final frame")
        self._next_tx = tx % 250 + 1
        payload = bytes(self._body) + data[4:]
        if self._length is not None:
            if len(payload) < self._length or any(payload[self._length :]):
                raise ValueError("bad length or padding")
            payload = payload[: self._length]
        self._body.clear()
        self._length = None
        if self.startup and op != self.startup.pop(0):
            raise ValueError("incomplete handshake")
        if op not in (68, 74) and self.target != self.channel:
            raise ValueError("reply channel was not switched")
        self.sent.append((op, payload))
        body = b""
        if op == 68:
            body = payload[:8] + b"\x04"
        elif op == 74:
            if payload[:4] != bytes.fromhex("00000024"):
                raise ValueError("expected UUID")
            a = payload[4:]
            signed = {
                1: a + b"B" + _SERIAL + b"TEST",
                2: _SERIAL + a + b"BTEST",
                3: b"TEST" + _SERIAL + a + b"B",
            }
            self.proof = _text(hashlib.sha512(signed[self.mode]).hexdigest().encode())
            body = payload + _text(self.channel.encode()) + _text(b"B") + bytes([self.mode])
        elif op == 75:
            if payload != self.proof:
                raise ValueError("wrong proof")
            body = bytes([self.auth_result])
        elif op == 42:
            fields = {6: self.environment, 10: b"no", 5: b"stable"}
            body = b"".join(
                bytes((k, len(fields[k]))) + fields[k] for k in payload[1 : 1 + payload[0]]
            )
        elif op == 50:
            fields = {1: bytes([self.reachable]), 30: bytes.fromhex("6553f100"), 32: self.package}
            body = b"".join(
                bytes((k, len(fields[k]))) + fields[k] for k in payload[1 : 1 + payload[0]]
            )
        elif op == 46:
            if payload[:3] != b"\x01\x01\x01":
                raise ValueError("expected all three sides")
            body = self.active
            notify(self.broadcast, bytes.fromhex("020003e807d00bb80fa0138817701b581f40"))
            notify(self.broadcast, bytes.fromhex("050102"))
            notify(self.broadcast, bytes.fromhex("1cfe0108ca0307d0"))
        elif op == 44:
            side, code, duration = struct.unpack_from(">BBH", payload)
            if code == 39:
                extra = struct.pack(">iii", 1, duration, 1 + duration) + payload[-9:]
            elif code == 37:
                size = int.from_bytes(payload[5:7])
                extra = payload[5 : 8 + size + payload[7 + size]]
            else:
                raise ValueError("unexpected operation")
            body = b"\x07"
            self.active = (
                struct.pack(">BBBBHHB", 7, code, 3, side, duration, duration, len(extra)) + extra
            )
        elif op in (45, 48):
            self.active = b""
        elif op not in (10, 22, 23, 25, 41, 53, 56, 71, 72, 73, 76):
            raise ValueError("unexpected opcode")
        if op in (42, 46, 50, 74):
            for frame in packets(op, tx, body):
                notify(self.target, frame)
        else:
            notify(self.target, bytes((op, tx, 17, 1)) + body.ljust(16, b"\x00"))
        if op == 44:
            for frame in packets(20, tx, self.active):
                notify(self.broadcast, frame)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in _BASE_PROBES
            and error == "ServiceValidationError"
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
        ):
            return "Bryte Balance adjusts mattress firmness and has no adjustable base motors."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "bryte":
        return None
    return Recipe(
        Mattress(route),
        blocked_hold=True,
        extra={
            "zones:save": method("firmness", 0, "save", [10, 20, 30, 40, 50, 60, 70, 80]),
            "zones:restore": method("firmness", 0, "restore"),
            "adaptive:equalize": method("firmness", 1, "equalize", target=50),
            "adaptive:accentuate": method("firmness", 0, "accentuate", target=60, level=1.5),
            "bed:preferences": method("preferences", 2, {"bed_name": "Bed", "time_zone": "UTC"}),
            "side:preferences": method(
                "preferences", 0, {"profile": "A", "offset": 5, "privacy": True}
            ),
            "side:schedule": method(
                "preferences", 1, {"days": [{"day": 1, "wake": 420, "bed": 1340}]}
            ),
            "bed:package": method("control", 2, "package"),
            "bed:info": method("control", 2, "bed_info"),
            "side:occupied": method("control", 1, "occupied"),
            "timeline:start_stop": steps(
                method("play", 0, "A", 300, "[ 1 ]", "B"), method("stop_motion", 0, device="B")
            ),
            "side:reset": method("control", 1, "reset_side"),
            "bed:restart": method("control", 2, "restart"),
            "bed:reset": method("control", 2, "reset"),
        },
    )
