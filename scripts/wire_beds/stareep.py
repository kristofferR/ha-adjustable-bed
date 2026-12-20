"""Stareep A125 com.dreame.yuexsleep 1.1.0 (17), both Dec 5 addenda,
and A124 com.dreames.yuexsleep 1.0.6 (12), audit-corrected FI and MI.

Both reports are partial. The bed guide documents the shared FI/MI controls
and HA's Stretch and massage schedules. The synthetic address, GATT table
(one complete service), firmware, initial state, parser-shaped replies,
fragmentation, status cadence and link loss are test inputs. FI angle writes
are scene targets and MI base status is presence. Neither reports position.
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
                == "The selected Stareep address must offer an unambiguous Bluetooth write channel and notification channel."
            ):
                return "The held control cannot release on a link lost during the press."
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
        axes = {"head", "back", "legs", "feet"} if self.model == "mi70" else {"head"}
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
            self.lost_while_held = self.motion is not None
            self.motion = self.subscribed = None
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
            if now_ms < self.subscribed + delay:
                raise ValueError("Stareep write before notify setup settled")
            if self.model in _FI:
                if len(data) < 11 or data != _fi(data[4:-2]):
                    raise ValueError("invalid FI header or checksum")
                if reply := self._fi_reply(data[4:-2]):
                    notify(self.receiver, reply)
            elif reply := self._mi_reply(_mi_items(data), notify):
                notify(self.receiver, reply[:3])
                notify(self.receiver, reply[3:])
        else:
            raise ValueError("unexpected Stareep operation or characteristic")
        return b""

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
        status = bytes((0x53 if self.older else 0x81, 1, 1, 0, 0))
        if items == _BASE_QUERY:
            self.ready = True
            if self.lullaby is not None:
                return _mi_report(status, b"\xa9" + self.lullaby)
            return _mi_report(status)
        if not self.ready:
            raise ValueError("MI action before the base poll")
        if items in (
            (b"\x68\xff\x11\xff", b"\x69\xff\x11\xff"),
            (b"\x68\xff\x12\xff", b"\x69\xff\x12\xff"),
        ):
            return b""
        if len(items) != 1:
            raise ValueError("invalid MI item group")
        op, args = items[0][0], items[0][1:]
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
    if model in {"mi30", "fi21"}:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:legs_down"] = method("move_legs_down")
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=300)
