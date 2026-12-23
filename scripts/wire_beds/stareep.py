"""Stareep A125 com.dreame.yuexsleep 1.1.0 (17), both Dec 5 addenda,
and A124 com.dreames.yuexsleep 1.0.6 (12), audit-corrected FI and MI.

Both reports are partial. The bed guide documents the shared FI/MI controls
and HA's Stretch and massage schedules. The synthetic address, GATT table
(one complete service), firmware, initial state, parser-shaped replies,
fragmentation, status cadence and link loss are test inputs. FI angle writes
are scene targets and MI base status is presence. Neither reports position.

A327 com.dreame.yuexsleep 1.0.2 (8), scoped recheck accepted, adds the S3
mattress: firmness, modes, heating, alarms, bedtime, locks, travel limits,
breathing light and music. It names no reply to the poll 34/35 or to a write.
Here the poll answers with every type its screens parse without a query of
their own, 94 answers with the type it names, and writes only change state.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from scripts.wire_calls import Description, climate, method, set_value

from . import FiniteProbe, Notify, Recipe, Route

_FI = {"fi10", "fi11", "fi12", "fi21", "fi22"}
_FOUR_AXIS = {"fi21", "fi22"}
_MI = {"mi01", "mi10", "mi20", "mi21", "mi30"}
_PREFIX = b"\xff" * 4
# A327: the mattress cells P1.. that each S3 model's screen fills, and the warm models.
_CELLS = {
    "mi01": {*range(1, 7)}, "mi10": {*range(1, 12)} - {6}, "mi20": {*range(1, 13)},
    "mi30": {*range(1, 20)} - {10},
}
_WARM = {"mi20", "mi30"}
_OPEN = b"\xff"
_BASE_QUERY = (b"\x34\0", b"\x35\0")
_THERMAL_QUERY = (b"\x35\0",)
_STANDARD = bytes.fromhex("ff0c0a0064010c04")
_CIPHER = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB())


def _crc(data: bytes) -> int:
    crc = 0xFFFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def _fi(body: bytes) -> bytes:
    frame = _PREFIX + body
    check = _crc(frame) if body.startswith(b"\x05\x00") else sum(frame)
    return frame + check.to_bytes(2, "little")


def _mi_report(*items: bytes) -> bytes:
    """Synthetic AA10 reports keep whole cipher blocks."""
    tlvs = b"".join(bytes([len(item) + 1]) + item for item in items)
    data = bytes([len(tlvs) + 1]) + tlvs
    pad = 16 - len(data) % 16
    cipher = _CIPHER.encryptor()
    encrypted = cipher.update(data + bytes([pad]) * pad) + cipher.finalize()
    frame = bytes((0xAA, 0x10, len(encrypted) + 5)) + encrypted
    return frame + _crc(frame).to_bytes(2, "little")


def _mi_items(frame: bytes, *, full_crc: bool = False) -> tuple[bytes, ...]:
    """Validate an Android write, including its BigInteger and short-CRC quirks."""
    if len(frame) < 6 or frame[:2] != b"\xaa\x10" or frame[2] != len(frame):
        raise ValueError("invalid MI length or header")
    crc = _crc(frame[:-2])
    # One prepended zero nibble. An unpaired final nibble is dropped.
    if crc < 256 and not full_crc:
        trailer = bytes((0, crc if crc < 16 else crc >> 4))
    else:
        trailer = crc.to_bytes(2, "little")
    if frame[-2:] != trailer:
        raise ValueError("invalid MI CRC")
    encrypted = frame[3:-2]
    cipher = _CIPHER.decryptor()
    plain = cipher.update(bytes(-len(encrypted) % 16) + encrypted) + cipher.finalize()
    pad = plain[-1]
    if (
        not 1 <= pad <= 16
        or plain[-pad:] != bytes([pad]) * pad
        or plain[0] != len(plain) - pad
        or plain[0] < 3
    ):
        raise ValueError("invalid MI padding or message length")
    items = []
    offset = 1
    while offset < plain[0]:
        size = plain[offset]
        if size < 2 or offset + size > plain[0]:
            raise ValueError("invalid MI TLV length")
        items.append(plain[offset + 1 : offset + size])
        offset += size
    return tuple(items)


def _merge(previous: bytes | bytearray, changes: bytes) -> bytes:
    return bytes(old if new == 255 else new for old, new in zip(previous, changes, strict=True))


@dataclass
class Stareep:
    model: str
    older: bool
    writer: str
    receiver: str
    firmware: tuple[int, ...]
    massage: list[int]
    lullaby: bytes | None
    subscribed: int | None = None
    ready: bool = False
    motion: int | None = None
    lost_while_held: bool = False
    lamp: int = 0
    lock: int = 0x0A
    snore: bytes = bytes.fromhex("020011000000")
    sensor: int = 1
    sleep_massage: int = 0
    rate: int = 1
    alarm: bytes | None = None
    climate: bytearray = field(
        default_factory=lambda: bytearray.fromhex("0100010a010e0115ffff000000000000")
    )
    adjustment: bytes = b"\x01\x02"
    base: bool = True
    version: bytes = b"00.00.68"
    # Percent times 1.8 for 20 cells, then values the app stores but never shows.
    pressure: list[int] = field(default_factory=lambda: [54 + 9 * (cell % 6) for cell in range(20)])
    modes: dict[int, bytes] = field(
        default_factory=lambda: {0x68: b"\x01\x00\x01", 0x69: b"\x00\x02\x00"}
    )
    heat: dict[int, bytes] = field(default_factory=lambda: {
        0x20: bytes((1, 22, 0, 6, 30, 0x1F, 35, 34, 0, 25)), 0x02: bytes((0, 0, 0, 0, 0, 0, 30, 30, 0, 0)),
    })
    settings: dict[int, bytes] = field(default_factory=lambda: {
        0x6A: bytes((1, 7, 30, 0x1F, 0, 8, 0, 0x60, 0, 0, 0, 0)),
        0x6B: bytes((0, 6, 45, 0x7F, 0, 0, 0, 0, 0, 0, 0, 0)),
        0x91: b"\x01\x03", 0x9E: b"\x01\x0a\0\0\0\0", 0x90: b"\x03\x03",
        0x58: bytes((7, 15, 22, 0, 6, 30, 23, 0)), 0x8D: b"\0", 0x93: b"\x01",
        0xA5: b"\x01\x03\x01\xe0\x01\xe0", 0xD1: bytes((2, 0, 0, 0, 40, 0, 0, 0, 0)),
    })

    @property
    def loss_deadline_ms(self) -> int:
        return 1200 if self.model in _FI else 1000

    @property
    def rate_supported(self) -> bool:
        return self.firmware >= ((1, 6, 14) if self.model in _FOUR_AXIS else (4, 0, 12))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if (
                name == "fault:link_loss"
                and self.model in {"fi21", "mi30"}
                and self.lost_while_held
                and error == "BedNotConnectedError"
                and detail
                == "Home Assistant could not confirm that the bed received Stop on the original Bluetooth connection."
            ):
                return "The link is gone; the next one sends the owed STOP first."
            if (
                self.model == "fi11"
                and self.ready
                and not self.rate_supported
                and name
                in {
                    "select:stareep_sleep_aid_rate=fast",
                    "select:stareep_sleep_aid_rate=moderate",
                    "select:stareep_sleep_aid_rate=slow",
                }
                and error == "ServiceValidationError"
                and detail
                == "The bed no longer offers this option. Reload the bed, then try again."
            ):
                return "The reported FI11 firmware is below the 4.0.12 rate-setting threshold."
            return None
        if error != "ServiceValidationError":
            return None
        absent = {"memory_recall_1": "memory positions", "memory_program_1": "memory programming"}
        if self.model not in _FI or self.model == "fi10":
            absent["massage_off"] = "massage"
        if self.model not in _FI and self.model != "mi30":
            absent.update(lights_on="night light", lights_off="night light")
        if self.model == "mi70":
            absent.update(
                preset_flat="raw or repeated commands", preset_zero_g="raw or repeated commands"
            )
        if not self.base:
            presets = ("preset_flat", "preset_zero_g")
            absent.update(dict.fromkeys(presets, "raw or repeated commands"))
            absent["preset_anti_snore"] = "this preset"
        axes = {"head", "back", "legs", "feet"} if self.model == "mi70" or not self.base else {"head"}
        if self.model not in _FOUR_AXIS:
            for axis in axes:
                absent[f"{axis}_stop"] = "this motor"
                for direction in ("up", "down"):
                    absent[f"{axis}_{direction}"] = "this movement or hold duration"
        if name in absent and detail == f"Contract Test Bed does not support {absent[name]}.":
            return f"{self.model.upper()} has no {name} action on the selected route."
        return None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            # The bed runs on; the next link starts with this motor's STOP.
            self.lost_while_held = self.motion is not None
            self.subscribed = None
            self.ready = False
        elif action == "before":
            if not self.ready:
                raise ValueError("missing Stareep startup exchange")
            if self.motion is not None:
                raise ValueError("Stareep arrow ended without a matching STOP")
        elif action == "subscribe" and uuid == self.receiver and self.subscribed is None:
            self.subscribed = now_ms
        elif action == "write" and uuid == self.writer and self.subscribed is not None:
            delay = 1200 if self.older and self.model in _MI else 200
            owed = self.motion is not None and not self.ready
            if now_ms < self.subscribed + (200 if owed else delay):
                raise ValueError("Stareep write before notify setup settled")
            if owed and data != self._owed_stop():
                raise ValueError("a new link starts with the STOP the old one owed")
            if self.model in _FI:
                if len(data) < 11 or data != _fi(data[4:-2]):
                    raise ValueError("invalid FI header or checksum")
                if reply := self._fi_reply(data[4:-2]):
                    notify(self.receiver, reply)
            elif reply := self._mi_reply(items := self._decode(data), notify):
                notify(self.receiver, reply[:3])
                notify(self.receiver, reply[3:])
                if self.model in _CELLS and items == _BASE_QUERY:
                    notify(self.receiver, self._mattress_report())
        else:
            raise ValueError("unexpected Stareep operation or characteristic")
        return b""

    def _owed_stop(self) -> bytes:
        if self.model in _FI:
            return _fi(bytes.fromhex("0500000000"))
        slots = bytes(0 if slot == self.motion else 255 for slot in range(4))
        # Neither frame has a short CRC or a leading zero block byte.
        return _mi_report(b"\x92" + slots)

    def _decode(self, data: bytes) -> tuple[bytes, ...]:
        """S3 mattress commands keep whole blocks and both CRC bytes, unlike the app's sender."""
        whole = len(data) % 16 == 5 and data[-2:] == _crc(data[:-2]).to_bytes(2, "little")
        return _mi_items(data, full_crc=whole and self.model in _CELLS)

    def _fi_reply(self, body: bytes) -> bytes:
        if body.startswith(b"\x05\x00") and len(body) == 5:
            return self._fi_control(*body[2:])
        if body[:2] != b"\x01\x00" or body[3] != len(body) + 6:
            raise ValueError("invalid FI type or length")
        op, args = body[2], body[4:]
        if op == 0xF1 and args == b"\0":
            self.ready = not self.rate_supported
            return _PREFIX + b"\x01\x01" + bytes(7) + bytes(self.firmware)
        if op == 0x16 and len(args) == 10:
            speed, part, target = args[:3]
            # FI12 includes head and waist targets. Even FI10/11 have the
            # zero-angle preamble to Flexible Help Stand.
            if (
                speed != 0x55
                or part not in (1, 2, 3, 4)
                or any(args[3:])
                or target > {1: 6, 2: 60, 3: 45, 4: 4}[part]
                or (self.model in {"fi10", "fi11"} and part in (1, 4) and target)
            ):
                raise ValueError("invalid FI scene target")
            return b""
        if op == 0x01 and len(args) == 7:
            h, m, s, day, y, month, d = args
            if datetime(2000 + y, month, d, h, m, s).isoweekday() != day:
                raise ValueError("invalid FI local clock weekday")
            # Deliver the stored 04 13 status on the next clock exchange.
            # Its timing is synthetic. The app has no separate alarm read here.
            return self.alarm or b""
        if op == 0x02 and len(args) == 9:
            action, h, m, sec, days, repeat, mode, massage, ring = args
            if (
                action not in (1, 0xA1)
                or h > 23
                or m > 59
                or sec
                or days & 1
                or repeat != bool(days)
                or mode not in (1, 3)
                or max(massage, ring) > 1
            ):
                raise ValueError("invalid FI alarm")
            self.alarm = _fi(
                bytes.fromhex("01000413") + bytes([0x0F if action == 1 else 0]) + args[1:]
            )
            return b""
        if op == 0x1D and self.rate_supported and len(args) == 10:
            if args == b"\x0a" + bytes(9):
                self.ready = True
                return _fi(body[:6] + bytes([self.rate]) + bytes(7))
            if args[:2] == b"\x6f\0" and args[2] <= 2 and not any(args[3:]):
                self.rate = args[2]
                return _fi(body)
        if self.model == "fi10":
            raise ValueError("unavailable FI10 setting")
        if op == 0x2C and len(args) == 7:
            if args == b"\xff" + bytes(6):
                return _fi(body[:5] + self.snore)
            if (
                args[0] == args[2] == 0
                and args[1] <= 2
                and args[3] in (17, 18, 19)
                and (self.model != "fi11" or args[3] == self.snore[2])
                and not any(args[4:])
            ):
                self.snore = args[1:]
                return b""
        if op == 0x39 and args in (b"\0\0", b"\0\x01"):
            self.sensor = args[1]
            return b""
        if op == 0x3A and args == b"\x0f\0":
            return _fi(body[:5] + bytes([self.sensor]))
        if op == 0x1A and len(args) == 10:
            if args == b"\x0a" + bytes(9):
                return _fi(body[:6] + bytes([self.sleep_massage]) + bytes(7))
            if args[:2] == b"\x6f\0" and args[2] <= 1 and not any(args[3:]):
                self.sleep_massage = args[2]
                return b""
        if op == 0x1C and args == b"\x04" + bytes(9):
            return _fi(body[:5] + bytes(self.massage) + bytes(5))
        raise ValueError(f"unsupported FI setting {body.hex()}")

    def _fi_control(self, action: int, value: int, op: int) -> bytes:
        if action == 5:
            if (value, op) == (0xFF, 0x23):
                return _fi(bytes((5, 0, 1, self.lamp, 0x23)))
            if op == 0x0C:
                if value == 0x0F:
                    return _fi(bytes((5, 0, 6, self.lock, 0x0C)))
                if value in (0x0A, 0x0C):
                    self.lock = value
                    return b""
        if action != 0:
            raise ValueError("unknown FI control group")
        if op == 0x23 and value <= 10:
            self.lamp = value
            return b""
        if value == 10 and op in (5, 9, 15):
            return b""
        if value != 0:
            raise ValueError("invalid FI control argument")
        if op == 0:
            self.motion = None
        elif op in (3, 4, 6, 7) or (self.model in _FOUR_AXIS and op in (1, 2, 13, 14)):
            if self.motion is not None:
                raise ValueError("unreleased FI arrow")
            self.motion = op
        elif op in (8, 0x6A, 0x28, 0x48) or (self.model in _FOUR_AXIS and op == 0x4E):
            return b""
        elif op == 0x4B:
            self.lamp = 0
        elif op in (0x19, 0x1A, 0x1B):
            return _fi(bytes((5, 0, 6, 0, op)))
        elif self.model == "fi10" and op not in (0x55, 0x16):
            # The two massage pre-frames occur in FI10 scenes as well.
            raise ValueError("no FI10 massage controls")
        elif 0x4F <= op <= 0x56:
            zone, level = divmod(op - 0x4F, 4)
            self.massage[zone] = level
        elif 0x57 <= op <= 0x5A:
            self.massage[2] = op - 0x57
        elif 0x16 <= op <= 0x18:
            self.massage[3] = op - 0x16
        else:
            raise ValueError(f"unknown FI control {op:x}")
        return b""

    def _mi_reply(self, items: tuple[bytes, ...], notify: Notify) -> bytes:
        if self.model == "mi70":
            return self._thermal(items)
        # A124 P2 reports motor presence under 53. A125 Dec 5 Q3 reports 81.
        status = bytes((0x53 if self.older else 0x81, self.base, self.base, 0, 0))
        if items == _BASE_QUERY:
            self.ready = True
            if self.lullaby is not None:
                return _mi_report(status, b"\xa9" + self.lullaby)
            return _mi_report(status)
        if not self.ready and self.motion is None:
            raise ValueError("MI action before the base poll")
        if items in (
            (b"\x68\xff\x11\xff", b"\x69\xff\x11\xff"),
            (b"\x68\xff\x12\xff", b"\x69\xff\x12\xff"),
        ):
            return b""
        if len(items) != 1:
            raise ValueError("invalid MI item group")
        op, args = items[0][0], items[0][1:]
        if self.model in _CELLS and (reply := self._mattress(op, args)) is not None:
            return reply
        if not self.base and op in (0x92, 0x53, 0x18):
            raise ValueError("motor command without a motor base")
        if op == 0x92 and len(args) == 4:
            if args == bytes(4) and self.motion is None:
                return b""  # Stretch cancellation.
            if args[2:] != b"\xff\xff" or args[:2].count(255) != 1:
                raise ValueError("MI common motion uses only one base slot")
            slot = int(args[0] == 255)
            if args[slot] == 0 and self.motion in (None, slot):
                self.motion = None
            elif args[slot] in (1, 2) and self.motion is None:
                self.motion = slot
            else:
                raise ValueError("invalid MI direction or release slot")
            return b""
        if op == 0x53 and len(args) == 2 and args[1] == 255 and args[0] in (1, 3, 5, 6, 9, 13):
            return b""
        if op == 0x18 and args in (bytes.fromhex("1014ffff0101"), bytes.fromhex("000000000101")):
            if args[0]:
                # Synthetic presence every 10 s during the 40 s raised step
                # keeps the 15 s MI watchdog armed without claiming an angle.
                subscribed = self.subscribed
                report = _mi_report(status)

                def presence() -> None:
                    if self.subscribed == subscribed:
                        notify(self.receiver, report)

                for delay in (10, 20, 30, 40):
                    asyncio.get_running_loop().call_later(delay, presence)
            return b""
        if self.model == "mi30":
            if op == 0xA9 and len(args) == 8:
                return self._lullaby(args)
            if op == 0xAC and len(args) == 4:
                if args == b"\0\xff\xff\xff":
                    return _mi_report(b"\xac" + bytes(4))
                if (
                    args[0] == 1
                    and args[1] <= 100
                    and int.from_bytes(args[2:], "big") in {15, 30, 60, 120, 180, 240, 480}
                ):
                    return _mi_report(items[0])
        raise ValueError(f"unsupported {self.model} command {items[0].hex()}")

    def _mattress_report(self) -> bytes:
        words = b"".join(value.to_bytes(2, "big") for value in self.pressure)
        items = [
            b"\x8c" + words + words + bytes(20),
            *(bytes((op,)) + value for op, value in self.modes.items()),
            b"\x93" + self.settings[0x93],
            b"\x14" + self.version,
        ]
        if self.model != "mi01":
            items.append(b"\x8d" + self.settings[0x8D])
        if self.model in _WARM:
            items += [bytes((0x66, region)) + value for region, value in self.heat.items()]
            # Asleep on the left, out of bed on the right.
            items.append(bytes((0x72, 58, 14, 1, 3, 61, 15, 0, 4)))
        if self.model == "mi30":
            items += [bytes((op,)) + self.settings[op] for op in (0xA5, 0xD1)]
        return _mi_report(*items)

    def _mattress(self, op: int, args: bytes) -> bytes | None:
        """One S3 mattress write, or None for a command of the motor base."""
        warm, ultra = self.model in _WARM, self.model == "mi30"
        state = self.settings
        if op == 0x94 and args in (b"\x6a", b"\x6b", b"\x91", b"\x9e\x01", b"\x58", b"\x90"):
            if args[0] == 0x90 and not warm or args[0] in (0x90, 0x91, 0x9E) and not self.base:
                raise ValueError("no page asks for this S3 setting")
            # The app reads the alarms only from a report of at least 13 bytes.
            return _mi_report(args[:1] + state[args[0]] + (b"\0" if args[0] in (0x6A, 0x6B) else b""))
        if op == 0x8B and len(args) == 46 and args[:40] == _OPEN * 40:
            mask, value = int.from_bytes(args[40:44], "big"), int.from_bytes(args[44:], "big")
            cells = {bit + 1 for bit in range(32) if mask >> bit & 1}
            if not cells or not cells <= _CELLS[self.model] or not 54 <= value <= 180:
                raise ValueError("no such S3 mattress cell or firmness")
            for cell in cells:
                self.pressure[cell - 1] = value
        elif op in self.modes and len(args) == 3 and args.count(255) == 2:
            allowed = (
                {0, 1, 0x0F, 0x1F} if ultra else {0, 1},
                {0, 1} if self.model == "mi01" else {0, 1, 2},
                {0, 1} if warm else set(),
            )
            if not all(value in {*choices, 255} for value, choices in zip(args, allowed, strict=True)):
                raise ValueError("no such S3 mode")
            self.modes[op] = _merge(self.modes[op], args)
        elif op == 0x66 and warm and len(args) == 11 and args[0] in self.heat:
            now, timer = args[1:8] == _OPEN * 7, args[8:] == _OPEN * 3
            if now and 30 <= args[8] <= 42 and int.from_bytes(args[9:], "big") in {
                0, 15, 30, 45, 60, 120, 240, 480,
            }:
                self.heat[args[0]] = self.heat[args[0]][:7] + args[8:]
            elif timer and (args[1] == 1 and args[6] and 30 <= args[7] <= 42 or args[1:8] == bytes(
                (0, 0, 0, 0, 0, 0x1F, 30)
            )):
                self.heat[args[0]] = args[1:8] + self.heat[args[0]][7:]
            else:
                raise ValueError("invalid S3 heating")
        elif op in (0x6A, 0x6B) and len(args) == 12:
            state[op] = _merge(state[op], args)
        elif (
            op == 0x91 and self.base and sorted(args) in ([1, 255], [3, 255])
            or op == 0x9E and self.base and args[:2] in (b"\x01\x07", b"\x01\x0a", b"\x01\x0e", b"\xff\0")
            and args[2:] == bytes(4)
            or op == 0x90 and self.base and warm and args in (b"\x01\x01", b"\x02\x02", b"\x03\x03")
            or op == 0x58 and len(args) == 8 and _OPEN * 4 in (args[:4], args[4:])
            or op == 0x8D and self.model != "mi01" and args in (b"\0", b"\x01")
            or op == 0x93 and args in (b"\0", b"\x01")
        ):
            state[op] = args if op == 0x9E else _merge(state[op], args)
        elif op == 0x74 and self.base and self.model != "mi01":
            if len(args) != 2 or args[0] not in (1, 2, 0xAA) or args[1] not in (2, 4):
                raise ValueError("invalid S3 travel limit")
        elif op == 0x67 and self.base and self.model != "mi01" and args == b"\xaa":
            pass
        elif op == 0xA5 and ultra and len(args) == 6 and args[0] <= 1 and 1 <= args[1] <= 5:
            if args[4:] != state[op][4:] or int.from_bytes(args[2:4], "big") not in (10, 480, 600):
                raise ValueError("invalid S3 breathing light")
            state[op] = args
        elif op == 0xD1 and ultra and len(args) == 9 and args[:8].count(255) == 7:
            field_, value = next((i, v) for i, v in enumerate(args[:8]) if v != 255)
            choices = {
                1: {0, 1}, 2: {0, 1}, 4: set(range(101)), 5: {0, 15, 30, 45, 60, 120, 240},
                6: {0, 1, 2}, 7: {0, 1},
            }
            if value not in choices.get(field_, ()) or field_ == 5 and args[8]:
                raise ValueError("invalid S3 music command")
            if field_ != 2:
                state[op] = _merge(state[op][:8], args[:8]) + bytes((value if field_ == 5 else args[8],))
        elif op == 0x18 and self.base and len(args) == 6 and args[2:] == b"\xff\xff\x08\x08":
            if not all(steps == 0 or 3 <= steps <= 20 for steps in args[:2]):
                raise ValueError("invalid S3 base angle")
        else:
            return None
        return b""

    def _lullaby(self, args: bytes) -> bytes:
        previous = self.lullaby or (b"\0" + _STANDARD[1:])
        indices = tuple(i for i, b in enumerate(args) if b != 255)
        if not (
            args == _STANDARD
            or (indices == (0,) and args[0] <= 1)
            or (indices in ((1,), (2,)) and 6 <= args[indices[0]] <= 18)
            or (indices == (3, 4) and args[3] <= 100 and args[4] == min(args[3], previous[4]))
            or (indices == (4,) and args[4] <= previous[3])
        ):
            raise ValueError("invalid MI30 lullaby edit")
        self.lullaby = _merge(previous, args)
        return _mi_report(b"\xa9" + self.lullaby)

    def _thermal(self, items: tuple[bytes, ...]) -> bytes:
        if items == _THERMAL_QUERY:
            self.ready = True
            return _mi_report(b"\xe7" + self.climate, b"\xf0" + self.adjustment)
        if self.ready and len(items) == 1:
            op, args = items[0][0], items[0][1:]
            if (
                op in (0xE0, 0xF0)
                and len(args) == 2
                and args.count(255) == 1
                and min(args) <= (1 if op == 0xE0 else 2)
            ):
                if op == 0xE0:
                    self.climate[:2] = _merge(self.climate[:2], args)
                else:
                    self.adjustment = _merge(self.adjustment, args)
            elif (
                op == 0xE1
                and len(args) == 3
                and args[0] <= 1
                and 160 <= int.from_bytes(args[1:], "big") <= 400
            ):
                index = 4 + args[0] * 4
                self.climate[index : index + 2] = args[1:]
            else:
                raise ValueError("unsupported MI70 thermal command")
        else:
            raise ValueError("unexpected MI70 poll or controls before setup")
        return b""


def _massage_calls() -> dict[str, Description]:
    calls = {"massage:both_off": method("massage_off")}
    for zone in ("back", "leg"):
        key = f"stareep_{zone}_massage"
        for active in (False, True):
            label = "active" if active else "inactive"
            if active:
                calls[f"massage:{zone}:start"] = set_value("switch", key, True)
            for minutes in (10, 20, 30):
                calls[f"{label}:{key}_timer={minutes}"] = set_value(
                    "select", key + "_timer", str(minutes)
                )
            for rate in (1, 4):
                calls[f"{label}:{key}_frequency={rate}"] = set_value(
                    "number", key + "_frequency", rate
                )
        for level in (1, 2):
            calls[f"active:{key}_intensity={level}"] = set_value(
                "number", key + "_intensity", level
            )
        calls[f"massage:{zone}:stop"] = set_value("switch", key, False)
    return calls


def _mattress_calls(model: str) -> dict[str, Description]:
    def alarm(side: str, slot: int, *, enabled: bool = True) -> Description:
        return method("configure_alarm", {"alarm": {
            "enabled": enabled, "hour": 6, "minute": 45, "weekdays": [0, 2, 4], "slot": slot,
            "mattress_side": side, "reference_time": "local_start", "record_identity": None,
        }})

    calls = {
        "alarm:left_2": alarm("left", 2),
        "alarm:right_1_off": alarm("right", 1, enabled=False),
        "firmness:several": method(
            "set_firmness",
            ["left_left_hip", "right_right_hip"] if model == "mi20" else ["left_waist", "right_waist"],
            73,
        ),
        "mattress:readback": method("async_refresh_diagnostics"),
    }
    if model in _WARM:
        calls["heating:left_40"] = climate("stareep_left_heating", temperature=40)
    return calls


def build(route: Route) -> Recipe | None:
    model = route.variant
    profile = route.entry_data.get("stareep_app_profile", "global")
    if (
        route.bed_type != "stareep"
        or model not in _FI | _MI | {"mi70"}
        or profile not in {"global", "v106"}
        or (profile == "v106" and model == "mi70")
        or not route.entry_data.get("stareep_receiver")
    ):
        return None
    props = route.layout.get("properties", {})
    pairs = []
    for chars in route.layout.get("services", {}).values():
        writer = next(
            (
                c
                for c in chars
                if {"write", "write-without-response"}.intersection(props.get(c, ()))
            ),
            None,
        )
        notify = next((c for c in chars if "notify" in props.get(c, ())), None)
        if writer and notify:
            pairs.append((writer, notify))
    # A125's root and second addendum differ on competing complete services.
    if len(pairs) != 1 or "write-without-response" not in props[pairs[0][0]]:
        return None
    options = route.receiver_options
    firmware = tuple(options.get("firmware", (1, 6, 14) if model in _FOUR_AXIS else (4, 0, 12)))
    gears = options.get("massage_gears", [0, 0])
    minimum = options.get("lullaby_minimum")
    bed = Stareep(
        model,
        profile == "v106",
        *pairs[0],
        firmware,
        [*gears, 0, 0],
        bytes((1, 12, 10, 100, minimum, 1, 12, 4)) if minimum is not None else None,
        base=options.get("base", True),
        version=str(options.get("version", "00.00.68")).encode(),
    )
    if model == "mi70":
        return Recipe(
            bed,
            finite=FiniteProbe(
                climate("stareep_left_temperature", temperature=30), 5, 3, cancel_only=True
            ),
            extra={
                "thermal:readback": method("async_refresh_diagnostics"),
                "thermal:left_30": climate("stareep_left_temperature", temperature=30),
                "thermal:right_30": climate("stareep_right_temperature", temperature=30),
            },
        )
    extra = {}
    if model in _FI:
        if model != "fi10":
            extra.update(_massage_calls())
        extra["alarm:weekly"] = method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": True,
                    "hour": 6,
                    "minute": 30,
                    "weekdays": list(range(7)),
                    "wake_action": "zero_g",
                    "massage": True,
                    "sound": "alarm",
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        )
        extra["alarm:readback"] = method("sync_clock")
    if model == "mi30":
        for key, value in (
            ("start_frequency", 12),
            ("end_frequency", 10),
            ("minimum_brightness", 25),
            ("maximum_brightness", 80),
        ):
            extra[f"lullaby:{key}"] = set_value("number", f"stareep_lullaby_{key}", value)
        extra["night:timer"] = method("set_light_timer", "30 min")
        extra["night:level"] = method("set_light_level", 50)
    if model in _CELLS:
        extra.update(_mattress_calls(model))
    if model in {"mi30", "fi21"} and bed.base:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:legs_down"] = method("move_legs_down")
    if not bed.base:
        # Nothing to hold: a setting is one write.
        probe = FiniteProbe(climate("stareep_left_heating", power=True), 5, 3, cancel_only=True)
        return Recipe(bed, finite=probe, extra=extra)
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=300)
