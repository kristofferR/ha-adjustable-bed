"""Luna, com.yuanfang.luna 1.0.12 (1001203), A133 P1–P7 and Dec 3 corrections.

The app establishes the selection rules, packet formats and parsers. The
initial states, reporting cadence, movement speeds, identity, additional
GATT service and loss of a connection are synthetic. The captured ATT
modes follow the properties of the test layouts.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any, NamedTuple

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_calls import Description, method, set_value, steps, timed_move

BED_TYPES = ("yuanfang_luna",)
_BT = "-0000-1000-8000-00805f9b34fb"
_SINO = "00010203-0405-0607-0809-0a0b0c0d080"
_OKIN = "-c591-e131-0eb8-a30e24fe1275"
_MM = "-43e6-47b7-9cb0-5fc21d4ae340"
_MATTRESSES = {"meimeng", "sino_mattress"}
_PREFERRED = {
    "aidi": ("0000ffe0" + _BT, "0000ffe1" + _BT),
    "jinyatu": ("0000fff0" + _BT, "0000fff1" + _BT),
    "meimeng": ("8653000a" + _MM, "8653000c" + _MM),
    "okin": ("5a020001" + _OKIN, "5a020002" + _OKIN),
    "sino_frame": (_SINO + "8", _SINO + "a"),
    "sino_mattress": (_SINO + "8", _SINO + "a"),
    "xiaomeng": ("0000fff0" + _BT, None),
}
type Reply = Callable[[bytes], None]


class _Endpoint(NamedTuple):
    service: str
    tx: str
    rx: str | None


def _endpoint(product: str, layout: dict[str, Any]) -> _Endpoint | None:
    service, preferred = _PREFERRED[product]
    services = layout.get("services", {})
    chars = services.get(service, ())
    props = layout.get("properties", {})
    default = props.get("*", ("write", "write-without-response", "notify", "indicate"))

    def has(char: str, *modes: str) -> bool:
        return bool(set(modes).intersection(props.get(char, default)))

    writers = [c for c in chars if has(c, "write", "write-without-response")]
    if not writers:
        return None
    tx = preferred if preferred and preferred in chars else writers[0]
    rx: str | None = tx
    match product:
        case "meimeng":
            if "8653000b" + _MM in chars:
                rx = "8653000b" + _MM
        case "okin":
            # The app tests UUID *or* property in discovery order.
            tx = next(c for c in chars if c == preferred or c in writers)
            rx = next((c for c in chars if c == "5a020003" + _OKIN or has(c, "notify")), tx)
        case "sino_frame" | "sino_mattress":
            if product == "sino_frame" and preferred not in writers:
                tx = next((c for c in writers if has(c, "write")), writers[0])
            sources = [c for c in chars if has(c, "notify", "indicate")]
            rx = preferred if preferred in sources else next(iter(sources), tx)
        case "xiaomeng":
            rx = next((c for c in chars if has(c, "notify")), None)
    if tx not in writers or (rx is not None and not has(rx, "notify", "indicate")):
        return None
    if any(chars.count(c) != 1 for c in (tx, rx) if c is not None):
        return None
    if not layout.get("service_scoped") and any(
        tx in others or rx in others for svc, others in services.items() if svc != service
    ):
        return None
    return _Endpoint(service, tx, rx)


class _Luna:
    def __init__(self, product: str, endpoint: _Endpoint) -> None:
        self.product = product
        self.endpoint = endpoint
        self.subscribed = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != self.endpoint.service:
            raise ValueError("wrong Luna service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        rx = self.endpoint.rx
        if action == "disconnect":
            self.subscribed = False
            self.disconnect()
        elif action == "subscribe" and uuid == rx and not self.subscribed:
            self.subscribed = True
        elif rx is not None and not self.subscribed:
            raise ValueError("Luna write before subscription")
        elif action == "before":
            self.boundary(now_ms)
        elif action == "write" and uuid == self.endpoint.tx:

            def reply(packet: bytes) -> None:
                if rx is not None and self.subscribed:
                    notify(rx, packet)

            self.write(data, now_ms, reply)
        else:
            raise ValueError(f"unexpected Luna {action} on {uuid}")
        return b""

    def write(self, data: bytes, now_ms: int, reply: Reply) -> None:
        raise NotImplementedError

    def boundary(self, now_ms: int) -> None:
        """Check completion of the preceding independent action."""

    def disconnect(self) -> None:
        """Clear any transient gesture or session state."""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if self.product in _MATTRESSES:
            motor_probes = {
                f"{axis}_{action}"
                for axis in ("back", "head", "legs", "feet")
                for action in ("up", "down", "stop")
            }
            if (
                name in motor_probes | {"stop_all"}
                and detail == "Contract Test Bed does not support Motor movement."
            ):
                return "P3 and P6 have mattress settings without a frame motor gesture."
            if (name, detail) in {
                ("memory_recall_1", "Contract Test Bed does not support Memory position."),
                ("memory_program_1", "Contract Test Bed does not support Save memory."),
            }:
                return "P3 and P6 have no frame memory slots."
            if name == "preset_flat" and detail == "Contract Test Bed does not support Flat.":
                return "P3 and P6 have no frame Flat preset."
        if self.product in {"jinyatu", "xiaomeng"}:
            if (
                name in {"memory_recall_1", "memory_program_1"}
                and detail == "Contract Test Bed does not support Memory position."
            ):
                return f"The {self.product} frame has no memory slots."
            missing = "preset_reading" if self.product == "jinyatu" else "preset_anti_snore"
            if name == missing and detail == "Contract Test Bed does not support Preset.":
                return f"This preset is absent from the {self.product} key table."
        return None


_AIDI_STOP = bytes.fromhex("ffffffff0500000000d700")
_AIDI_KEYS = {
    bytes.fromhex("ffffffff05000000039701"): (1, 1),
    bytes.fromhex("ffffffff0500000004d6c3"): (1, -1),
    bytes.fromhex("ffffffff05000000065702"): (2, 1),
    bytes.fromhex("ffffffff050000000796c2"): (2, -1),
}
_AIDI_FIXED = {
    bytes.fromhex("ffffffff" + tail)
    for tail in (
        "0500000008d6c6",
        "05000000051703",
        "05000000091706",
        "050000000f9704",
        "050005006a472e",
        "050000004e5734",
    )
}
_AIDI_SAVE = {
    bytes.fromhex("ffffffff050000a00a2f07"): 1,
    bytes.fromhex("ffffffff050000b00be307"): 2,
}
_AIDI_RECALL = {
    bytes.fromhex("ffffffff050000a10a2e97"): 1,
    bytes.fromhex("ffffffff050000b10be297"): 2,
}
_AIDI_LIMITS = (45, 60, 40, 10)


class _Aidi(_Luna):
    def __init__(self, product: str, endpoint: _Endpoint) -> None:
        super().__init__(product, endpoint)
        self.angles = [12.0, 34.0, 26.0, 5.0]
        self.targets: dict[int, tuple[int, float]] = {}
        self.direction: tuple[int, int] | None = None
        self.last_neutral_ms: int | None = None
        self.updated_ms = 0
        self.memories: dict[int, tuple[float, ...]] = {}
        self.samples: list[asyncio.TimerHandle] = []

    def _advance(self, now_ms: int) -> None:
        elapsed = (now_ms - self.updated_ms) / 1000
        self.updated_ms = now_ms
        if self.direction:
            axis, sign = self.direction
            self.angles[axis] = min(
                _AIDI_LIMITS[axis], max(0, self.angles[axis] + sign * 5 * elapsed)
            )
        for axis, (target, speed) in tuple(self.targets.items()):
            distance = target - self.angles[axis]
            step = min(abs(distance), elapsed * speed)
            self.angles[axis] += step if distance >= 0 else -step
            if step == abs(distance):
                del self.targets[axis]

    def _report(self, now_ms: int, reply: Reply) -> None:
        self._advance(now_ms)
        states = [0x35] * 4
        if self.direction:
            axis, sign = self.direction
            states[axis] = 0xAA if sign > 0 else 0x55
        for axis, (target, _) in self.targets.items():
            states[axis] = 0xAA if target > self.angles[axis] else 0x55
        report = bytes.fromhex("ffffffff01001814") + bytes(
            (0, *map(round, self.angles), *states, 0)
        )
        reply(report + sum(report).to_bytes(2, "little"))

    def _release(self) -> None:
        for sample in self.samples:
            sample.cancel()
        self.samples.clear()
        self.direction = None

    def disconnect(self) -> None:
        self._release()
        self.last_neutral_ms = None

    def boundary(self, now_ms: int) -> None:
        if self.direction:
            raise ValueError("AiDi movement without neutral")
        self.last_neutral_ms = None

    def write(self, data: bytes, now_ms: int, reply: Reply) -> None:
        self._advance(now_ms)
        if data == _AIDI_STOP:
            self._release()
            self.last_neutral_ms = now_ms
        elif data == bytes.fromhex("ffffffff01001714a0000000000000000000c804"):
            self._report(now_ms, reply)
        elif self.direction:
            raise ValueError("AiDi command before release")
        elif data in _AIDI_KEYS:
            self.direction = _AIDI_KEYS[data]
            self.targets.pop(self.direction[0], None)
            # A latched key has no refresh writes. These unsolicited samples
            # belong to the delivered press and stop with its neutral edge.
            self._report(now_ms, reply)
            loop = asyncio.get_running_loop()
            for delay in (400, 1000):
                self.samples.append(
                    loop.call_later(delay / 1000, self._report, now_ms + delay, reply)
                )
        elif data in _AIDI_FIXED or data in _AIDI_SAVE or data in _AIDI_RECALL:
            if self.last_neutral_ms is None or now_ms - self.last_neutral_ms != 427:
                raise ValueError("AiDi preset requires the 420 ms neutral preamble")
            self.last_neutral_ms = None
            if data in _AIDI_SAVE:
                self.memories[_AIDI_SAVE[data]] = tuple(self.angles)
            elif data in _AIDI_RECALL:
                if saved := self.memories.get(_AIDI_RECALL[data]):
                    self.angles[:] = saved
                    self.targets.clear()
            elif data == bytes.fromhex("ffffffff0500000008d6c6"):
                self.angles[:] = [0.0] * 4
                self.targets.clear()
        elif data == bytes.fromhex("ffffffff03002800039f09"):
            return
        elif (
            len(data) == 20
            and data[:8] == bytes.fromhex("ffffffff01001614")
            and data[11:18] == bytes(7)
            and sum(data[:-2]).to_bytes(2, "little") == data[-2:]
            and 30 <= data[8] <= 100
            and data[9] in (2, 3)
            and data[10] <= _AIDI_LIMITS[data[9] - 1]
        ):
            self.targets[data[9] - 1] = (data[10], data[8] / 10)
        else:
            raise ValueError("invalid AiDi command")


class _Jinyatu(_Luna):
    def __init__(self, product: str, endpoint: _Endpoint) -> None:
        super().__init__(product, endpoint)
        self.started = 0
        self.previous: tuple[int, int] | None = None

    def disconnect(self) -> None:
        self.started = 0
        self.previous = None

    def boundary(self, now_ms: int) -> None:
        # P2 ends a stream by not scheduling another refresh.
        self.previous = None

    def write(self, data: bytes, now_ms: int, reply: Reply) -> None:
        if (
            len(data) != 11
            or data[:2] != b"\xee\xbf"
            or data[-2:] != b"\r\n"
            or sum(data[:7]).to_bytes(2, "big") != data[7:9]
        ):
            raise ValueError("invalid Jinyatu envelope")
        group, fixed, code, value, tail = data[2:7]
        if self.started < 2:
            if data[2:7] != bytes((0xFB, 0xE0 + self.started, 0, 0, 0)):
                raise ValueError("Jinyatu requires E0 and E1")
            if not self.started:
                reply(bytes.fromhex("eebffbe0010203038e0d0a"))
            self.started += 1
            return
        if group != 0xFA or fixed or tail:
            raise ValueError("invalid Jinyatu command group")
        if code in range(113, 120) and 1 <= value <= 60:
            self.previous = (code, now_ms)
            return
        if value:
            raise ValueError("invalid Jinyatu duration")
        if code in (3, 4, 10, 11):
            if self.previous:
                key, at = self.previous
                delta = now_ms - at
                # The reset worker interleaves both down keys every 400 ms.
                if not (
                    (key == code and delta in (400, 407))
                    or (key, code, delta) in ((10, 11, 127), (11, 10, 273))
                ):
                    raise ValueError("invalid Jinyatu refresh")
            self.previous = (code, now_ms)
        elif code in (17, 18, 19, 20, 21, 22, 23, 29, 30, 127):
            duration = {17: 113, 21: 114, 20: 115, 22: 116, 23: 117, 29: 118, 30: 119}.get(code)
            if duration is not None and self.previous != (duration, now_ms - 127):
                raise ValueError("Jinyatu preset missing its duration")
            if code != 127:
                self.previous = None
        else:
            raise ValueError("unknown Jinyatu action")


class _Okin(_Luna):
    def __init__(self, product: str, endpoint: _Endpoint, motors: int) -> None:
        super().__init__(product, endpoint)
        self.motors = motors
        self.startup = 0
        self.press: tuple[bytes, int] | None = None

    def disconnect(self) -> None:
        self.startup = 0
        self.press = None

    def boundary(self, now_ms: int) -> None:
        # The next command may follow idle time. Only the caller knows the hold duration.
        self.press = None

    def write(self, data: bytes, now_ms: int, reply: Reply) -> None:
        if self.startup < 3:
            expected = ("55890000810800030000e224b8c8", "550000008200", "550000008300")
            if data.hex() != expected[self.startup]:
                raise ValueError("invalid Okin startup order")
            self.startup += 1
            if self.startup == 1:
                # P4 uses the first nonzero count in this pair.
                reply(bytes.fromhex("5503000081020003" if self.motors == 3 else "5502000081020200"))
            elif self.startup == 3:
                reply(bytes.fromhex("55010000180101"))  # Unsolicited P4-18 light state.
            return
        payload = data[6:]
        if (
            len(data) < 6
            or data[0] != 0x55
            or data[2:4] != b"\x00\x00"
            or len(payload) != data[5]
            or sum(payload) % 256 != data[1]
        ):
            raise ValueError("invalid Okin envelope")
        opcode = data[4]
        if opcode == 1 and len(payload) == self.motors + 1 and payload[0] == self.motors:
            values = payload[1:]
            if values == b"\x83" * self.motors:
                self.press = None
                return
            if (
                values.count(0x83) == self.motors - 1
                and set(values) <= {0x68, 0x83, 0x85}
                and values[2:] == b"\x83" * (self.motors - 2)
            ):
                if self.press:
                    key, at = self.press
                    if values != key or now_ms - at not in (500, 507):
                        raise ValueError("invalid Okin refresh")
                self.press = (values, now_ms)
                return
        if self.press:
            raise ValueError("Okin control before gesture completion")
        if opcode == 0x82 and not payload:
            return
        if opcode == 2 and len(payload) == 1 and payload[0] in (1, 2, 3, 4, 5, 6, 128):
            return
        if opcode == 4 and payload in (b"\x05", b"\x06"):
            return
        raise ValueError("Okin action unavailable on this receiver")


class _Xiaomeng(_Luna):
    loss_write_count = 2
    loss_deadline_ms = 807  # First refresh at 400 ms, then one period after its completion.

    def __init__(self, product: str, endpoint: _Endpoint) -> None:
        super().__init__(product, endpoint)
        self.held: tuple[bytes, int] | None = None
        self.lost_during_press = False
        self.queried = False

    def boundary(self, now_ms: int) -> None:
        if self.held:
            raise ValueError("Xiaomeng movement missing matching release")

    def disconnect(self) -> None:
        self.lost_during_press = self.held is not None
        self.held = None
        self.queried = False

    def write(self, data: bytes, now_ms: int, reply: Reply) -> None:
        if data == b"get_mac=?\r\n":
            self.queried = True
            reply(b"MAC=02:00:00:00:00:01\r\n")
            return
        if not self.queried or not data.startswith(b"setkey=") or not data.endswith(b"\r\n"):
            raise ValueError("invalid Xiaomeng command or missing identity query")
        key, separator, edge = data[7:-2].partition(b",")
        if key in {b"0400", b"4000", b"1000", b"0080"}:
            if self.held and key != self.held[0]:
                raise ValueError("Xiaomeng key changed before release")
            if edge == b"01":
                if self.held and now_ms - self.held[1] not in (400, 407):
                    raise ValueError("invalid Xiaomeng refresh")
                self.held = (key, now_ms)
                return
            if edge == b"00" and self.held:
                self.held = None
                return
        if (
            not self.held
            and not separator
            and key in {b"8000", b"0002", b"0020", b"0010", b"0200", b"0800", b"0100", b"0008"}
        ):
            return
        raise ValueError("invalid Xiaomeng key or edge")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_during_press
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "Xiaomeng lost its original connection during a held direction."
        return super().intended(name, error, detail, declared=declared)


def _crc(data: bytes) -> bytes:
    crc = 0xFFFF
    for octet in data:
        crc ^= octet
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc.to_bytes(2, "little")


class _Meimeng(_Luna):
    def __init__(self, product: str, endpoint: _Endpoint) -> None:
        super().__init__(product, endpoint)
        self.buffer = bytearray()
        self.started = False
        self.firmness = [40] * 12
        # Auto, sleep mode and snore. FF leaves an existing field alone.
        self.sides = [bytearray((0, 255, 0)), bytearray((0, 255, 0))]

    def disconnect(self) -> None:
        self.buffer.clear()
        self.started = False

    def boundary(self, now_ms: int) -> None:
        if self.buffer:
            raise ValueError("unfinished Meimeng frame")

    def _status(self) -> bytes:
        # P3-09's plain 8-bit TLV envelope, using the status parser's
        # occupancy, auto, mode, snore and twelve BE16 pressure fields.
        left, right = self.sides
        records = bytes(
            (4, 55, 1, 0, 4, 65, left[0], right[0], 5, 104, *left, 5, 105, *right, 26, 98)
        )
        records += b"".join(level.to_bytes(2, "big") for level in self.firmness)
        packet = bytes((0xAA, 0x20, len(records) + 6, len(records) + 1)) + records
        return packet + _crc(packet)

    def write(self, data: bytes, now_ms: int, reply: Reply) -> None:
        self.buffer.extend(data)
        if len(self.buffer) < 3:
            return
        size = self.buffer[2]
        if self.buffer[:2] != b"\xaa\x10" or size < 21 or (size - 5) % 16:
            raise ValueError("invalid Meimeng envelope")
        if len(self.buffer) < size:
            return
        frame = bytes(self.buffer)
        self.buffer.clear()
        if len(frame) != size or _crc(frame[:-2]) != frame[-2:]:
            raise ValueError("bad Meimeng CRC or length")
        decrypt = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB()).decryptor()
        plain = decrypt.update(frame[3:-2]) + decrypt.finalize()
        length = plain[0]
        pad = len(plain) - length
        if (
            length < 3
            or not 1 <= pad <= 16
            or plain[length:] != bytes((pad,)) * pad
            or plain[1] != length - 1
        ):
            raise ValueError("invalid Meimeng TLV length or padding")
        kind, payload = plain[2], plain[3:length]
        if kind == 52 and payload == b"\x00":
            self.started = True
            reply(self._status())
        elif not self.started:
            raise ValueError("Meimeng command before status request")
        elif kind == 18 and len(payload) == 4 and int.from_bytes(payload, "big") > 0:
            return
        elif kind == 54 and len(payload) == 2 and all(value in (0, 1) for value in payload):
            self.sides[payload[0]][:2] = bytes((payload[1], 255))
        elif kind == 98 and len(payload) == 24:
            values = [int.from_bytes(payload[i : i + 2], "big") for i in range(0, 24, 2)]
            if not any(values) or any(v and not 10 <= v <= 100 for v in values):
                raise ValueError("invalid Meimeng pressure")
            self.firmness[:] = [new or old for new, old in zip(values, self.firmness, strict=True)]
        elif kind in (104, 105) and len(payload) == 3:
            auto, mode, snore = payload
            if auto not in (0, 1, 255) or mode not in (0, 1, 2, 9, 255) or snore not in (0, 1, 255):
                raise ValueError("invalid Meimeng mode")
            for index, value in enumerate(payload):
                if value != 255:
                    self.sides[kind - 104][index] = value
        elif (
            kind == 117 and len(payload) == 2 and all(value in (0, 1, 2, 255) for value in payload)
        ):
            return
        else:
            raise ValueError("unknown Meimeng control")


def _json_line(method: str, params: list[dict[str, Any]]) -> bytes:
    message = {"method": method, "clientToken": "", "params": params}
    return json.dumps(message, separators=(",", ":")).encode() + b"\r\n"


class _Sino(_Luna):
    def __init__(self, product: str, endpoint: _Endpoint, heating: bool) -> None:
        super().__init__(product, endpoint)
        self.buffer = bytearray()
        self.mattress = product == "sino_mattress"
        self.heating = heating
        self.armed_clock = False
        self.clock_set = False
        self.held: int | None = None
        self.pattern: tuple[int, int] | None = None
        self.properties: dict[tuple[int, int], str | int] = {(2, 1): 0, (2, 2): 4}
        if self.mattress:
            self.properties = {
                (3, 1): 1,
                (3, 4): 62,
                (7, 1): 34 if heating else 0,
                (7, 2): 32 if heating else 0,
                **{(5, slot): 40 for slot in range(1, 13)},
                **{(6, slot): 0 for slot in (1, 4, 7, 8)},
                **{(8, slot): "0000000000" for slot in range(1, 11)},
                (8, 6): "02a2071e02",  # P6-04 as a previously stored alarm.
            }

    def disconnect(self) -> None:
        self.buffer.clear()
        self.held = self.pattern = None
        self.armed_clock = self.clock_set = False

    def boundary(self, now_ms: int) -> None:
        if self.buffer or self.pattern or self.armed_clock:
            raise ValueError("unfinished Sino transaction")
        if self.held is not None:
            raise ValueError("missing Sino axis release")

    def write(self, data: bytes, now_ms: int, reply: Reply) -> None:
        self.buffer.extend(data)
        if len(self.buffer) > 512:
            raise ValueError("overlong Sino message")
        if not self.buffer.endswith(b"\r\n"):
            return
        line = bytes(self.buffer)
        self.buffer.clear()
        frame = json.loads(line)
        method, params = frame["method"], frame["params"]
        if line != _json_line(method, params) or not isinstance(params, list):
            raise ValueError("invalid Sino envelope")
        if any(type(row["siid"]) is not int or type(row["piid"]) is not int for row in params):
            raise ValueError("invalid Sino property")
        if method == "get_status" and self.clock_set and not self.armed_clock:
            self._status(params, reply)
            return
        if method != "control" or len(params) != 1 or list(params[0]) != ["siid", "piid", "value"]:
            raise ValueError("invalid Sino control")
        row = params[0]
        service, prop, value = row["siid"], row["piid"], row["value"]
        clock_service, clock_prop = (9, 2) if self.mattress else (8, 3)
        if self.armed_clock:
            if (
                (service, prop) != (clock_service, clock_prop)
                or type(value) is not int
                or value <= 0
            ):
                raise ValueError("Sino clock requires epoch after zone")
            self.armed_clock = False
            self.clock_set = True
        elif service == clock_service and prop == 4 and type(value) is int and value == 80:
            self.armed_clock = True
        elif not self.clock_set:
            raise ValueError("Sino control before clock")
        elif self.mattress:
            self._mattress(service, prop, value)
        elif type(value) is int:
            self._frame(service, prop, value, reply)
        else:
            raise ValueError("invalid Sino frame value")

    def _status(self, params: list[dict], reply: Reply) -> None:
        if len(params) > 2:
            raise ValueError("Sino queries are batched in pairs")
        answers = []
        for row in params:
            service, prop = row["siid"], row["piid"]
            limits = {3: 8, 4: 8, 5: 24, 6: 8, 7: 4, 8: 10} if self.mattress else {2: 2}
            if list(row) != ["siid", "piid"] or not 1 <= prop <= limits.get(service, 0):
                raise ValueError("invalid Sino status query")
            if (service, prop) in self.properties:
                answers.append({**row, "value": self.properties[service, prop], "code": 0})
        if answers:
            reply(_json_line("get_status_reply", answers))

    def _frame(self, service: int, prop: int, value: int, reply: Reply) -> None:
        if self.held is not None:
            if (service, prop, value) != (11, self.held, 0):
                raise ValueError("wrong Sino axis release")
            self.held = None
        elif service == 11 and prop in (1, 3) and value in (1, 2):
            self.held = prop
        elif service == 10 and prop in (1, 2, 3) and 0 <= value <= 100:
            # P5-15 acknowledges a commanded target. It is not an angle sensor.
            reply(
                _json_line(
                    "control_reply",
                    [
                        {"siid": 10, "piid": prop, "value": value, "code": 0},
                        {"siid": 2, "piid": 1, "code": 1},
                    ],
                )
            )
        elif (service, prop) == (2, 2) and value in (1, 2, 3, 4, 7, 10, 14, 15, 17, 18):
            self.properties[2, 2] = value
        elif service != 8 or prop not in (1, 2) or value != 1:
            raise ValueError("unavailable Sino frame command")

    def _mattress(self, service: int, prop: int, value: int | str) -> None:
        if self.pattern:
            field, maximum = self.pattern
            if (service, prop) != (6, field) or type(value) is not int or not 0 <= value <= maximum:
                raise ValueError("wrong Sino mattress pattern")
            self.pattern = None
        elif service == 8 and 1 <= prop <= 10 and isinstance(value, str):
            record = bytes.fromhex(value)
            if (
                len(record) != 5
                or value != record.hex()
                or record[0] not in (0, 1, 2)
                or record[2] > 23
                or record[3] > 59
                or record[4] > 2
            ):
                raise ValueError("invalid Sino mattress alarm")
        elif type(value) is int:
            if service == 6 and prop in (1, 4) and 0 <= value <= 3:
                if value == 2:
                    self.pattern = (prop + 1, 2)
                elif value == 3:
                    self.pattern = (prop + 2, 5)
            elif not (
                (service == 5 and 13 <= prop <= 24 and 10 <= value <= 100)
                or (service == 6 and prop in (7, 8) and value in (0, 1))
                or (service == 7 and prop in (3, 4) and self.heating and 0 <= value <= 60)
            ):
                raise ValueError("unavailable Sino mattress control")
        else:
            raise ValueError("invalid Sino mattress value")
        self.properties[service, prop] = value


def _alarm(*, weekdays: list[int], enabled: bool = True) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 7,
                "minute": 30,
                "weekdays": weekdays,
                "slot": 1,
                "mattress_side": "right",
                "wake_action": "wake_mode_2",
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    product = route.variant
    if route.bed_type not in BED_TYPES or not product or product not in _PREFERRED:
        return None
    endpoint = _endpoint(product, route.layout)
    if endpoint is None:
        return None
    extra: dict[str, Description] = {}
    diagnostics: tuple[str, ...] = ()
    finite = None
    setup = None
    loss = None
    bed: _Luna
    match product:
        case "aidi":
            bed = _Aidi(product, endpoint)
            setup = method("set_motor_position", "back", 40)
            extra = {
                "angle:after_hold": method("read_positions"),
                "angle:low": method("set_motor_position", "back", 25),
                "angle:high": method("set_motor_position", "back", 60),
                "angle:settled": {**method("read_positions"), "before": {"wait_ms": 1500}},
                "angle:save": method("program_memory_confirmed", 2),
                "angle:flat": method("preset_flat"),
                "angle:flat_report": {**method("read_positions"), "before": {"wait_ms": 4000}},
                "angle:recall": method("preset_memory", 2),
                "angle:recalled_report": method("read_positions"),
            }
        case "jinyatu":
            bed = _Jinyatu(product, endpoint)
            diagnostics = ("reply_e0",)
            extra["duration:lullaby"] = set_value("number", "luna_lullaby_minutes", 15)
            extra["duration:zero_g"] = steps(
                set_value("number", "luna_zero_g_minutes", 15), method("preset_zero_g")
            )
            extra["duration:cancel"] = method("stop_all")
        case "meimeng":
            bed = _Meimeng(product, endpoint)
            # A single mode-stop write, with the gesture interrupted in flight.
            finite = FiniteProbe(
                set_value("select", "luna_right_mode", "off"), 155, 153, cancel_only=True
            )
            extra["firmness:left_legs"] = set_value("number", "luna_left_legs_firmness", 40)
        case "okin":
            count = route.receiver_options.get("motor_count", 2)
            if type(count) is not int or count not in (2, 3):
                raise ValueError("invalid synthetic Okin motor count")
            bed = _Okin(product, endpoint, count)
            diagnostics = ("motor_count",)
            extra["gesture:short"] = timed_move("back", True, 599)
            extra["gesture:long"] = timed_move("back", True, 600)
        case "sino_frame" | "sino_mattress":
            heat = route.receiver_options.get("heating", False)
            if type(heat) is not bool:
                raise ValueError("invalid synthetic Sino heating capability")
            bed = _Sino(product, endpoint, heat)
            if product == "sino_mattress":
                finite = FiniteProbe(
                    set_value("select", "luna_left_mode", "smart"), 205, 203, cancel_only=True
                )
                extra = {
                    "firmness:left_waist": set_value("number", "luna_left_waist_firmness", 55),
                    "heat:right": set_value("number", "luna_right_mattress_heat_target", 35),
                    "alarm:disable_readback": _alarm(weekdays=[], enabled=False),
                    "alarm:weekly": _alarm(weekdays=[0, 4]),
                    "alarm:once": _alarm(weekdays=[]),
                    "alarm:disable_once": _alarm(weekdays=[], enabled=False),
                }
            else:
                diagnostics = ("fault", "mode")
        case "xiaomeng":
            bed = _Xiaomeng(product, endpoint)
            if endpoint.rx:
                diagnostics = ("identity_received",)
            loss = 600
            extra = {
                "cradle:exit": method("preset_reading"),
                "fault:link_loss": timed_move("back", False, 1500),
                "after_reconnect:legs": timed_move("legs", True, 750),
            }
        case _:
            return None
    # Let the real idle task run, then end it before unsubscribing.
    extra["session:idle"] = {
        **method("stop_keepalive"),
        "before": {"wait_ms": 31_000 if product == "xiaomeng" else 16_000},
    }
    if product == "sino_frame":
        extra["target:ack"] = method("set_motor_position", "back", 42)
    if product in ("jinyatu", "sino_frame", "xiaomeng"):
        extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if endpoint.rx is not None:
        extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        startup=("async_after_connect",),
        extra=extra,
        finite=finite,
        timed_lease=finite is None,
        renew=(1200, 800) if finite is None else None,
        lease_setup=setup,
        loss_after_ms=loss,
        observe_after_notify=diagnostics,
    )
