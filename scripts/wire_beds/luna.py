"""Luna com.yuanfang.luna 1.0.12 (1001203), A133 P1–P7 and audited addenda.

The app proves route selection, encodings and parser inputs, not physical
effects or effective Android ATT mode. Initial state, angle travel rates and
reply timing below are synthetic. Responses use only documented reply formats.
"""

from __future__ import annotations

import json
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from . import Notify, Recipe, Route

BED_TYPES = ("yuanfang_luna",)
_BT = "-0000-1000-8000-00805f9b34fb"
_SINO = "00010203-0405-0607-0809-0a0b0c0d080"
_OKIN = "-c591-e131-0eb8-a30e24fe1275"
_MM = "-43e6-47b7-9cb0-5fc21d4ae340"
_ROUTES = {
    "aidi": ("0000ffe0" + _BT, "0000ffe1" + _BT, "0000ffe1" + _BT),
    "jinyatu": ("0000fff0" + _BT, "0000fff1" + _BT, "0000fff1" + _BT),
    "meimeng": ("8653000a" + _MM, "8653000c" + _MM, "8653000b" + _MM),
    "okin": ("5a020001" + _OKIN, "5a020002" + _OKIN, "5a020003" + _OKIN),
    "sino_frame": (_SINO + "8", _SINO + "a", _SINO + "a"),
    "sino_mattress": (_SINO + "8", _SINO + "a", _SINO + "a"),
    "xiaomeng": ("0000fff0" + _BT, "0000fff1" + _BT, "0000fff1" + _BT),
}
_AIDI = bytes.fromhex("ffffffff")
_AIDI_KEYS = {
    bytes.fromhex(raw): (axis, direction)
    for raw, axis, direction in (
        ("050000000116c0", 1, 1),
        ("050000000256c1", 1, -1),
        ("05000000039701", 2, 1),
        ("0500000004d6c3", 2, -1),
        ("05000000065702", 3, 1),
        ("050000000796c2", 3, -1),
        ("050000000d16c5", 4, 1),
        ("050000000e56c4", 4, -1),
    )
}
_AIDI_STOP = bytes.fromhex("0500000000d700")
_AIDI_PRESETS = frozenset(
    bytes.fromhex(raw)
    for raw in (
        "0500000008d6c6",
        "05000000051703",
        "05000000091706",
        "050000000f9704",
        "050005006a472e",
        "050000004e5734",
    )
)
_AIDI_SAVE = {bytes.fromhex("050000a00a2f07"): 1, bytes.fromhex("050000b00be307"): 2}
_AIDI_RECALL = {bytes.fromhex("050000a10a2e97"): 1, bytes.fromhex("050000b10be297"): 2}
_AIDI_LIMITS = (45, 60, 40, 10)
_OKIN_HELLO = bytes.fromhex("55890000810800030000e224b8c8")
_XIAOMENG_KEYS = {b"0400", b"4000", b"1000", b"0080"}
_XIAOMENG_PRESETS = {b"8000", b"0002", b"0020", b"0010", b"0200", b"0800", b"0100", b"0008"}
_MATTRESSES = {"meimeng", "sino_mattress"}
_REFRESH = {"jinyatu": 400, "okin": 500, "xiaomeng": 400}


def _crc(data: bytes) -> bytes:
    crc = 0xFFFF
    for octet in data:
        crc ^= octet
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc.to_bytes(2, "little")


def _json_line(method: str, params: list[dict[str, Any]]) -> bytes:
    message = {"method": method, "clientToken": "", "params": params}
    return json.dumps(message, separators=(",", ":")).encode() + b"\r\n"


class Luna:
    """A fresh receiver for one explicitly selected app product."""

    def __init__(self, product: str, *, heating: bool = True, motors: int = 3) -> None:
        _, self.tx, self.rx = _ROUTES[product]
        self.product = product
        self.heating = heating
        self.motors = motors
        self.subscribed = False
        self.started = False
        self.buffer = bytearray()
        self.active: int | bytes | None = None
        self.last_motion_ms = -1
        self.last_neutral_ms: int | None = None
        self.angles = [12.0, 34.0, 26.0, 5.0]
        self.targets: dict[int, tuple[int, float]] = {}
        self.direction: tuple[int, int] | None = None
        self.updated_ms = 0
        self.memories: dict[int, tuple[float, ...] | int] = {}
        self.preset: int | bytes | None = None
        self.durations = dict.fromkeys(range(113, 120), 15)
        self.clock: int | None = None
        self.zone: int | None = None
        self.firmness = [40] * 12
        self.modes = [0, 0]
        self.snore = [False, False]
        self.adaptive = [0, 0]
        self.properties: dict[tuple[int, int], str | int] = {
            (3, 1): 1,
            (3, 4): 62,
            (7, 1): 34 if heating else 0,
            (7, 2): 32 if heating else 0,
            **{(5, slot): 40 for slot in range(1, 13)},
            **{(6, slot): 0 for slot in (1, 4, 7, 8)},
            **{(8, slot): "0000000000" for slot in range(1, 11)},
            (8, 6): "02a2071e02",  # A133-P6-04 as a synthetic previously stored alarm.
        }
        if product == "sino_frame":
            self.properties = {(2, 1): 0, (2, 2): 4}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == self.tx and self.subscribed:
            self._write(data, now_ms, notify)
        elif action in {"before", "disconnect"}:
            self._advance(now_ms)
            if self.buffer:
                raise ValueError("unfinished Luna message")
            # These routes use release edges. Okin may omit neutral on a short tap.
            if self.active is not None and self.product in {"aidi", "sino_frame", "xiaomeng"}:
                raise ValueError("Luna movement left active without its release")
            if action == "disconnect":
                self.subscribed = False
        else:
            raise ValueError(f"unexpected Luna {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        self._advance(now_ms)
        match self.product:
            case "aidi":
                self._aidi(data, now_ms, notify)
            case "jinyatu":
                self._jinyatu(data, now_ms, notify)
            case "okin":
                self._okin(data, now_ms, notify)
            case "xiaomeng":
                self._xiaomeng(data, now_ms)
            case "meimeng":
                self._meimeng(data, notify)
            case _:
                self.buffer.extend(data)
                if self.buffer.endswith(b"\r\n"):
                    message = bytes(self.buffer)
                    self.buffer.clear()
                    self._sino(message, now_ms, notify)
        if len(self.buffer) > 512:
            raise ValueError("overlong Luna message")

    def _refresh(self, key: int | bytes, now_ms: int) -> None:
        if key == self.active:
            interval = _REFRESH[self.product]
            if not interval <= now_ms - self.last_motion_ms <= interval + 7:
                raise ValueError("Luna movement outside its refresh cadence")
        self.active = key
        self.last_motion_ms = now_ms

    def _advance(self, now_ms: int) -> None:
        elapsed = (now_ms - self.updated_ms) / 1000
        self.updated_ms = now_ms
        if self.product in {"jinyatu", "okin"}:
            # Only the lease/press cadence is documented. No angle or hardware
            # watchdog period is modeled for these position-silent routes.
            if now_ms - self.last_motion_ms > _REFRESH[self.product] + 7:
                self.active = None
        if self.direction is not None:
            axis, direction = self.direction
            self.angles[axis] = min(
                _AIDI_LIMITS[axis], max(0, self.angles[axis] + direction * 5 * elapsed)
            )
        for axis, (target, speed) in tuple(self.targets.items()):
            distance = target - self.angles[axis]
            step = min(abs(distance), elapsed * speed)
            self.angles[axis] += step if distance >= 0 else -step
            if step == abs(distance):
                del self.targets[axis]

    def _aidi(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if not data.startswith(_AIDI):
            raise ValueError("invalid AiDi header")
        body = data[4:]
        if body == _AIDI_STOP:
            self.active = self.direction = None
            self.last_neutral_ms = now_ms
        elif body in _AIDI_KEYS:
            if self.active is not None:
                raise ValueError("AiDi moved again before release")
            axis, direction = _AIDI_KEYS[body]
            self.active = axis
            self.targets.pop(axis - 1, None)
            self.direction = axis - 1, direction
        elif body in _AIDI_PRESETS or body in _AIDI_SAVE or body in _AIDI_RECALL:
            if self.last_neutral_ms is None or now_ms - self.last_neutral_ms != 427:
                raise ValueError("AiDi preset requires the 420 ms STOP preamble")
            if body in _AIDI_SAVE:
                self.memories[_AIDI_SAVE[body]] = tuple(self.angles)
            elif body in _AIDI_RECALL:
                saved = self.memories.get(_AIDI_RECALL[body])
                if isinstance(saved, tuple):
                    self.angles[:] = saved
                    self.targets.clear()
            elif body == bytes.fromhex("0500000008d6c6"):
                self.angles[:] = [0.0] * 4
                self.targets.clear()
            self.preset = body
        elif body == bytes.fromhex("03002800039f09"):
            return
        elif data == bytes.fromhex("ffffffff01001714a0000000000000000000c804"):
            states = [0x35] * 4
            if self.direction is not None:
                axis, direction = self.direction
                states[axis] = 0xAA if direction > 0 else 0x55
            for axis, (target, _) in self.targets.items():
                states[axis] = 0xAA if target > self.angles[axis] else 0x55
            report = bytes.fromhex("ffffffff01001814") + bytes(
                (0, *map(round, self.angles), *states, 0)
            )
            notify(self.rx, report + sum(report).to_bytes(2, "little"))
        elif (
            len(data) == 20
            and body[:4] == bytes.fromhex("01001614")
            and data[11:18] == bytes(7)
            and sum(data[:-2]).to_bytes(2, "little") == data[-2:]
            and 30 <= data[8] <= 100
            and 1 <= data[9] <= 4
            and data[10] <= _AIDI_LIMITS[data[9] - 1]
        ):
            self.targets[data[9] - 1] = (data[10], data[8] / 10)
        else:
            raise ValueError("invalid AiDi command")

    def _jinyatu(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if (
            len(data) != 11
            or data[:2] != b"\xee\xbf"
            or data[-2:] != b"\r\n"
            or sum(data[:7]).to_bytes(2, "big") != data[7:9]
        ):
            raise ValueError("invalid Jinyatu envelope")
        if data[2:7] in (b"\xfb\xe0\x00\x00\x00", b"\xfb\xe1\x00\x00\x00"):
            if data[3] == 0xE0:
                notify(self.rx, bytes.fromhex("eebffbe0010203038e0d0a"))  # A133-P2-18
            return
        group, fixed, code, value, tail = data[2:7]
        if group != 0xFA or fixed or tail:
            raise ValueError("invalid Jinyatu command group")
        if code in self.durations and 1 <= value <= 60:
            self.durations[code] = value
        elif not value and code in (3, 4, 10, 11):
            self._refresh(code, now_ms)
        elif not value and code in (17, 18, 19, 20, 21, 22, 23, 29, 30, 127):
            if code != 127:
                self.preset = code
        else:
            raise ValueError("invalid Jinyatu action or duration")

    def _okin(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == _OKIN_HELLO and not self.started:
            self.started = True
            # Follow-up 1.0.12 parser vector reports three motor channels.
            notify(self.rx, bytes((0x55, self.motors, 0, 0, 0x81, 2, 0, self.motors)))
            return
        payload = data[6:]
        if (
            not self.started
            or len(data) < 6
            or data[0] != 0x55
            or data[2:4] != b"\x00\x00"
            or len(payload) != data[5]
            or sum(payload) % 256 != data[1]
        ):
            raise ValueError("invalid Okin envelope or missing handshake")
        opcode = data[4]
        if opcode in (0x82, 0x83) and not payload:
            return
        if opcode == 1 and len(payload) == self.motors + 1 and payload[0] == self.motors:
            values = payload[1:]
            if values == b"\x83" * self.motors:
                self.active = None
                return
            if (
                values.count(0x83) == self.motors - 1
                and set(values) <= {0x68, 0x83, 0x85}
                and values[2:] == b"\x83" * (self.motors - 2)
            ):
                self._refresh(values, now_ms)
                return
        if opcode == 2 and payload in tuple(bytes((n,)) for n in (1, 2, 3, 4, 5, 6, 128)):
            self.preset = payload[0]
            return
        if opcode == 4 and payload in (b"\x05", b"\x06"):
            self.memories[payload[0]] = self.preset if isinstance(self.preset, int) else 0
            return
        raise ValueError("Okin action unavailable on this receiver")

    def _xiaomeng(self, data: bytes, now_ms: int) -> None:
        if data == b"get_mac=?\r\n":
            return  # The report establishes the parser, but supplies no MAC reply fixture.
        if not data.startswith(b"setkey=") or not data.endswith(b"\r\n"):
            raise ValueError("invalid Xiaomeng command")
        key, _, edge = data[7:-2].partition(b",")
        if key in _XIAOMENG_PRESETS and not edge and b"," not in data:
            self.preset = key
        elif key in _XIAOMENG_KEYS and edge == b"01" and self.active in (None, key):
            self._refresh(key, now_ms)
        elif key in _XIAOMENG_KEYS and edge == b"00" and self.active in (None, key):
            self.active = None
        else:
            raise ValueError(
                "Xiaomeng release does not match its pressed key or action is unavailable"
            )

    def _meimeng(self, data: bytes, notify: Notify) -> None:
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
        padded = decrypt.update(frame[3:-2]) + decrypt.finalize()
        length = padded[0]
        pad = len(padded) - length
        if not 1 <= pad <= 16 or padded[length:] != bytes((pad,)) * pad or padded[1] != length - 1:
            raise ValueError("invalid Meimeng TLV length or padding")
        kind, payload = padded[2], padded[3:length]
        if kind == 52 and payload == b"\x00":
            # A133-P3-09 is the 0x20 plaintext notification envelope.
            # Reported fields 55 and 65 use documented presence/auto values.
            records = bytes((4, 55, 1, 0, 4, 65, *(int(mode != 0) for mode in self.modes)))
            reply = bytes((0xAA, 0x20, len(records) + 6, len(records) + 1)) + records
            notify(self.rx, reply + _crc(reply))
            self.started = True
        elif not self.started:
            raise ValueError("Meimeng command before its status exchange")
        elif kind == 18 and len(payload) == 4:
            self.clock = int.from_bytes(payload, "big")
        elif kind == 54 and len(payload) == 2 and all(value in (0, 1) for value in payload):
            self.modes[payload[0]] = payload[1]
        elif kind == 98 and len(payload) == 24:
            levels = [int.from_bytes(payload[i : i + 2], "big") for i in range(0, 24, 2)]
            if not any(levels) or any(level and not 10 <= level <= 100 for level in levels):
                raise ValueError("invalid Meimeng firmness")
            self.firmness[:] = [new or old for new, old in zip(levels, self.firmness, strict=True)]
        elif kind in (104, 105) and len(payload) == 3:
            auto, mode, snore = payload
            if auto not in (0, 1, 255) or mode not in (0, 1, 2, 9, 255) or snore not in (0, 1, 255):
                raise ValueError("invalid Meimeng mode")
            side = kind - 104
            if mode != 255:
                self.modes[side] = mode
            elif auto != 255:
                self.modes[side] = auto
            if snore != 255:
                self.snore[side] = bool(snore)
        elif (
            kind == 117 and len(payload) == 2 and all(level in (0, 1, 2, 255) for level in payload)
        ):
            self.adaptive[:] = [
                old if new == 255 else new for old, new in zip(self.adaptive, payload, strict=True)
            ]
        else:
            raise ValueError("unknown Meimeng control")

    def _sino(self, data: bytes, now_ms: int, notify: Notify) -> None:
        frame = json.loads(data)
        method, params = frame["method"], frame["params"]
        if data != _json_line(method, params) or not isinstance(params, list):
            raise ValueError("invalid Sino JSON envelope")
        if method == "get_status":
            replies = []
            if len(params) > 2:
                raise ValueError("Sino status allows two properties per request")
            for row in params:
                key = (row["siid"], row["piid"])
                if list(row) != ["siid", "piid"]:
                    raise ValueError("invalid Sino query property")
                if self.product == "sino_frame":
                    if key not in {(2, 1), (2, 2)}:
                        raise ValueError("Sino frame query used a mattress property")
                elif not _mattress_query(*key):
                    raise ValueError("unknown Sino mattress query")
                if key in self.properties:
                    replies.append({**row, "value": self.properties[key], "code": 0})
            if replies:
                notify(self.rx, _json_line("get_status_reply", replies))
            return
        if method != "control" or len(params) != 1 or list(params[0]) != ["siid", "piid", "value"]:
            raise ValueError("invalid Sino control message")
        row = params[0]
        service, prop, value = row["siid"], row["piid"], row["value"]
        if type(service) is not int or type(prop) is not int:
            raise ValueError("invalid Sino property")
        zone, clock = ((8, 4), (8, 3)) if self.product == "sino_frame" else ((9, 4), (9, 2))
        if (service, prop) == zone and value == 80:
            self.zone = value
        elif (service, prop) == clock and self.zone == 80 and type(value) is int and value > 0:
            self.clock = value
        elif self.product == "sino_frame" and type(value) is int:
            self._sino_frame(service, prop, value, now_ms, notify)
        elif self.product != "sino_mattress" or not self._sino_mattress(service, prop, value):
            raise ValueError("Sino control unavailable on this product")

    def _sino_frame(self, service: int, prop: int, value: int, now_ms: int, notify: Notify) -> None:
        if service == 11 and prop in (1, 3) and value in (0, 1, 2):
            if self.active not in (None, prop):
                raise ValueError("Sino frame released or started the wrong axis")
            self.active = prop if value else None
            self.last_motion_ms = now_ms
        elif service == 10 and prop in (1, 2, 3) and 0 <= value <= 100:
            self.properties[service, prop] = value
            # A133-P5-15 documents the exact SIID/PIID/value reply gate.
            notify(
                self.rx,
                _json_line(
                    "control_reply", [{"siid": service, "piid": prop, "value": value, "code": 0}]
                ),
            )
        elif (service, prop) == (2, 2) and value in (1, 2, 3, 4, 7, 10, 14, 15, 17, 18):
            self.preset = value
            self.properties[2, 2] = value
        elif service == 8 and prop in (1, 2) and value == 1:
            self.memories[prop] = self.preset if isinstance(self.preset, int) else 0
        else:
            raise ValueError("Sino frame property unavailable")

    def _sino_mattress(self, service: int, prop: int, value: int | str) -> bool:
        if service == 8 and 1 <= prop <= 10 and isinstance(value, str):
            alarm = bytes.fromhex(value)
            if (
                len(alarm) != 5
                or value != alarm.hex()
                or alarm[0] not in (0, 1, 2)
                or alarm[2] > 23
                or alarm[3] > 59
                or alarm[4] > 2
            ):
                raise ValueError("invalid Sino mattress alarm record")
        elif type(value) is int:
            if service == 5 and 13 <= prop <= 24 and 10 <= value <= 100:
                self.firmness[prop - 13] = value
            elif service == 6 and prop in (1, 4) and 0 <= value <= 3:
                self.modes[(prop - 1) // 3] = value
            elif service == 6 and (
                (prop in (2, 5) and self.modes[(prop - 2) // 3] == 2 and 0 <= value <= 2)
                or (prop in (3, 6) and self.modes[(prop - 3) // 3] == 3 and 0 <= value <= 5)
            ):
                pass
            elif service == 6 and prop in (7, 8) and value in (0, 1):
                self.snore[prop - 7] = bool(value)
            elif service != 7 or prop not in (3, 4) or not self.heating or not 0 <= value <= 60:
                return False
        else:
            return False
        self.properties[service, prop] = value
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.product == "meimeng"
            and name == "alarm:weekly"
            and declared
            and error == "unsupported"
            and detail == ""
        ):
            # Capture omits the exception text for an unwritten NotImplementedError.
            # The controller test independently checks the exact alarm refusal.
            return "A133 P3 J4550/5069 requires a complete three-slot bank; the existing slots cannot be read."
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
                return "A133 P3/P6 ordinary mattress controls have no frame motor gesture."
            if (name, detail) in {
                ("memory_recall_1", "Contract Test Bed does not support Memory position."),
                ("memory_program_1", "Contract Test Bed does not support Save memory."),
            }:
                return "A133 P3/P6 have mattress modes and no frame memory slots."
            if name == "preset_flat" and detail == "Contract Test Bed does not support Flat.":
                return "A133 P3/P6 have no frame flat preset."
        if self.product in {"jinyatu", "xiaomeng"}:
            if (
                name in {"memory_recall_1", "memory_program_1"}
                and detail == "Contract Test Bed does not support Memory position."
            ):
                return f"A133 {self.product} frame has no memory slots."
            missing_preset = "preset_reading" if self.product == "jinyatu" else "preset_anti_snore"
            if name == missing_preset and detail == "Contract Test Bed does not support Preset.":
                return f"A133 {self.product} frame has no such preset."
        return None


def _mattress_query(service: int, prop: int) -> bool:
    return (
        service in (3, 4)
        and 1 <= prop <= 8
        or service == 5
        and 1 <= prop <= 24
        or service == 6
        and 1 <= prop <= 8
        or service == 7
        and 1 <= prop <= 4
        or service == 8
        and 1 <= prop <= 10
    )


def _alarm(*, weekdays: list[int], enabled: bool = True) -> dict[str, Any]:
    return {
        "method": "configure_alarm",
        "args": [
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
            }
        ],
        "kwargs": {},
    }


def build(route: Route) -> Recipe | None:
    product = route.variant
    if product is None or product not in _ROUTES:
        return None
    service, tx, rx = _ROUTES[product]
    if not {tx, rx} <= set(route.layout.get("services", {}).get(service, ())):
        return None
    heating = route.receiver_options.get("heating", True)
    motors = route.receiver_options.get("motor_count", 3)
    if type(heating) is not bool or type(motors) is not int or motors not in (2, 3):
        raise ValueError("invalid synthetic Luna capabilities")
    bed = Luna(product, heating=heating, motors=motors)
    extra: dict[str, dict[str, Any]] = {}
    if product in _MATTRESSES:
        if product == "sino_mattress":
            # Disable first, proving the startup query populated the slot.
            extra["alarm:disable_readback"] = _alarm(weekdays=[], enabled=False)
        # Meimeng cannot safely replace a single slot in an unread alarm bank.
        extra["alarm:weekly"] = _alarm(weekdays=[0, 4])
        if product == "sino_mattress":
            extra["alarm:once"] = _alarm(weekdays=[])
    elif product == "aidi":
        extra["position:after_lease"] = {"method": "read_positions", "args": [], "kwargs": {}}
    elif product == "sino_frame":
        extra["position:ack"] = {"method": "set_motor_position", "args": ["back", 42], "kwargs": {}}
    if product in _REFRESH:
        # The service's ordinary timed lease preflights at the advertised
        # 30 s ceiling, which Luna rejects. Preserve that failure and exercise
        # both cancellation edges at the real motor callback's accepted cap.
        extra.update(
            {
                f"motion_within_10s_limit:{end}": {
                    "lease": end,
                    "action": "down",
                    "mode": "stream",
                    "ceiling_ms": 30000,
                    "duration_ms": 1250,
                    "renew_after_ms": 750,
                    "end_after_ms": end_after,
                    "move": {
                        "entity": "cover",
                        "key": "back",
                        "action": "timed_move",
                        "up": False,
                        "duration_ms": 10000,
                    },
                }
                for end, end_after in (("expire", 2000), ("stop", 1375))
            }
        )
    diagnostics = {"okin": ("motor_count",), "jinyatu": ("reply_e0",)}
    return Recipe(
        bed,
        extra=extra,
        blocked_hold=product in _MATTRESSES,
        timed_lease=product not in _MATTRESSES,
        renew=(1250, 750) if product not in _MATTRESSES else None,
        observe_after_notify=diagnostics.get(product, ()),
    )
