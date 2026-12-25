"""Stagehands (com.rovothome.stagehandss 1.0.0 / 12) Ceily and Wally BLE receiver model.

Built strictly from the frozen protocol report:
- P1 legacy direct writes: 1-byte motor on 0000ff21, 2-5-byte compact LED on 07ecc81b...0001
- P2 v2 multiplexed writes on c09827c2 (LE32(1) motor, LE32(2) LED) + HMAC-SHA256 auth
  over UTF8(DIS_Serial) || nonce16B with key "v2istheanswer"
- DIS firmware revision (2a26) selects LED on/off status encoding:
  < 1.0.8 = NONE, 1.0.8..1.x = ON_BIT, >= 2.0.0 or unparseable = LED_STATE
- 13-byte (0..100) and 23-byte (0..255 + palette RGB) LED status on 07ecc81b...0002
- Device Status TLV on 501a8cf5-98a7-4370-bb97-632c84910001 (read or one-shot notify)
- Big-endian >= 15-byte Event Log notifications on cc9762a6...2201
- User registration name (0401) and registered user list TLV (0402)
"""

from __future__ import annotations

import hashlib
import hmac
import struct

from scripts.wire_calls import Description, cover, method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_MOTOR_V1_SERVICE = "0000ff20-0000-1000-8000-00805f9b34fb"
_MOTOR_V1_WRITE = "0000ff21-0000-1000-8000-00805f9b34fb"

_LED_SERVICE = "07ecc81b-b952-47e6-a1f1-0999577f0000"
_LED_WRITE = "07ecc81b-b952-47e6-a1f1-0999577f0001"
_LED_STATUS = "07ecc81b-b952-47e6-a1f1-0999577f0002"

_V2_SERVICE = "1444862b-b565-4e67-bea3-ca66bfb0f22c"
_V2_WRITE = "c09827c2-96ac-428d-a8b7-16a40c531f19"

_DEVICE_STATUS_SERVICE = "501a8cf5-98a7-4370-bb97-632c84910000"
_DEVICE_STATUS = "501a8cf5-98a7-4370-bb97-632c84910001"

_EVENT_LOG_NOTIFY = "cc9762a6-bbb7-4b21-b2e2-153059032201"
_USER_NAME_WRITE = "cc9762a6-bbb7-4b21-b2e2-153059030401"
_USER_LIST_NOTIFY = "cc9762a6-bbb7-4b21-b2e2-153059030402"
_AUTH_NONCE_READ = "cc9762a6-bbb7-4b21-b2e2-153059030403"
_AUTH_HMAC_WRITE = "cc9762a6-bbb7-4b21-b2e2-153059030404"
_AUTH_STATUS_READ = "cc9762a6-bbb7-4b21-b2e2-153059030405"

_DIS_SERIAL = "00002a25-0000-1000-8000-00805f9b34fb"
_DIS_FW_REV = "00002a26-0000-1000-8000-00805f9b34fb"

_AUTH_KEY = b"v2istheanswer"
_NONCE = bytes(range(0x10, 0x20))

# Channel wire IDs: 0=MOOD, 1=DIRECT, 2=CEILING, 3=HEAD, 0xFF=ALL.
_CH_ORDER = (0, 1, 2, 3)

# Motion codes from Device Status TLV and Event Log Type 2:
# 0 = CLOSED, 1 = OPEN, 2 = CLOSING, 3 = OPENING.
_MOTION_CLOSED = 0
_MOTION_OPEN = 1
_MOTION_CLOSING = 2
_MOTION_OPENING = 3


def _encoding_for_fw(fw_rev: str) -> str:
    head = fw_rev.strip().split("-", 1)[0].lstrip("vV")
    nums = head.split(".")
    if len(nums) != 3 or not all(p.isdigit() for p in nums):
        return "led_state"
    ver = (int(nums[0]), int(nums[1]), int(nums[2]))
    if ver[0] >= 2:
        return "led_state"
    if ver >= (1, 0, 8):
        return "on_bit"
    return "none"


class StagehandsBed:
    """Simulated Stagehands Ceily/Wally firmware validating P1/P2 frames and auth."""

    def __init__(
        self,
        *,
        model: str,
        v2: bool,
        fw_rev: str,
        serial: str,
        led_23b: bool,
        initial_pos_pct: int,
        notify_only_status: bool,
    ) -> None:
        self.model = model
        self.v2 = v2
        self.fw_rev = fw_rev
        self.encoding = _encoding_for_fw(fw_rev)
        self.serial = serial
        self.led_23b = led_23b
        self.notify_only_status = notify_only_status

        self.subscribed: set[str] = set()
        self.authenticated = not v2
        self.motion_code = (
            _MOTION_OPEN
            if initial_pos_pct >= 100
            else (_MOTION_CLOSED if initial_pos_pct <= 0 else _MOTION_OPENING)
        )
        self.pos_pct = initial_pos_pct
        self._event_ts = 1_700_000_000

        # Per-channel (is_on, brightness_0_100)
        self.channels: dict[int, list[int]] = {
            0: [1, 40],   # MOOD
            1: [1, 80],   # DIRECT
            2: [1, 60],   # CEILING
            3: [1, 100],  # HEAD
        }
        self.color_index = 0
        self.palette = [
            (255, 255, 255),
            (255, 220, 180),
            (255, 128, 77),
        ]
        self.users: list[tuple[str, bytes, int, int]] = [
            ("Owner", bytes.fromhex("aabbccddee01"), 1, 1_700_000_100)
        ]

    def _encode_led_status(self) -> bytes:
        out = bytearray()
        for ch in _CH_ORDER:
            is_on, pct = self.channels[ch]
            raw_b = round(pct * 255 / 100) if self.led_23b else pct
            if self.encoding == "none":
                raw_b = raw_b if is_on else 0
                mode = 0
            elif self.encoding == "on_bit":
                mode = 0x81 if is_on else 0x01
            else:
                mode = 1 if is_on else 0
            out.extend((ch, raw_b & 0xFF, mode & 0xFF))
        out.append(self.color_index & 0xFF)
        if self.led_23b:
            for r, g, b in self.palette:
                out.extend((r, g, b))
            out.append(0)
        return bytes(out)

    def _encode_device_status(self) -> bytes:
        # [version=1, count=1, tag=1, len=3, motion_code, reserved=0, raw_pos_pct]
        return bytes((0x01, 0x01, 0x01, 0x03, self.motion_code & 0xFF, 0x00, self.pos_pct & 0xFF))

    def _encode_user_list(self) -> bytes:
        out = bytearray()
        for name, mac6, active, ts_s in self.users:
            raw_name = name.encode("utf-8")
            out.extend((0x01, len(raw_name)))
            out.extend(raw_name)
            out.extend(mac6)
            out.append(active & 0xFF)
            out.extend(struct.pack("<I", ts_s))
        return bytes(out)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        del now_ms
        if action == "disconnect":
            self.subscribed.clear()
            self.authenticated = not self.v2
            return b""
        if action == "before":
            return b""

        if action == "subscribe":
            if uuid not in (
                _EVENT_LOG_NOTIFY,
                _LED_STATUS,
                _DEVICE_STATUS,
                _USER_LIST_NOTIFY,
                _USER_NAME_WRITE,
            ):
                raise ValueError(f"Unexpected subscribe on {uuid}")
            self.subscribed.add(uuid)
            if uuid == _DEVICE_STATUS and self.notify_only_status:
                notify(_DEVICE_STATUS, self._encode_device_status())
            elif uuid == _USER_LIST_NOTIFY:
                notify(_USER_LIST_NOTIFY, self._encode_user_list())
            return b""

        if action == "read":
            if uuid == _DIS_FW_REV:
                return self.fw_rev.encode("utf-8")
            if uuid == _DIS_SERIAL and self.v2:
                return self.serial.encode("utf-8")
            if uuid == _AUTH_NONCE_READ and self.v2:
                return _NONCE
            if uuid == _AUTH_STATUS_READ and self.v2:
                return b"\x01" if self.authenticated else b"\x00"
            if uuid == _LED_STATUS:
                if not self.authenticated:
                    raise ValueError("LED status read before V2 authentication")
                return self._encode_led_status()
            if uuid == _DEVICE_STATUS and not self.notify_only_status:
                if not self.authenticated:
                    raise ValueError("Device status read before V2 authentication")
                return self._encode_device_status()
            raise ValueError(f"Unexpected read on {uuid}")

        if action == "write":
            if uuid == _AUTH_HMAC_WRITE and self.v2:
                expected = hmac.new(
                    _AUTH_KEY, self.serial.encode("utf-8") + _NONCE, hashlib.sha256
                ).digest()
                if data != expected:
                    raise ValueError("V2 HMAC-SHA256 mismatch")
                self.authenticated = True
                return b""

            if _EVENT_LOG_NOTIFY not in self.subscribed or _LED_STATUS not in self.subscribed:
                raise ValueError("Control write before essential notifications subscribed")
            if not self.authenticated:
                raise ValueError("Control write before V2 authentication")

            if uuid == _USER_NAME_WRITE:
                if not 1 <= len(data) <= 32:
                    raise ValueError(f"Invalid user name length: {len(data)}")
                name = data.decode("utf-8")
                mac6 = bytes.fromhex(f"aabbccddee{len(self.users) + 1:02x}")
                self.users.append((name, mac6, 1, 1_700_000_200 + len(self.users)))
                if _USER_LIST_NOTIFY in self.subscribed:
                    notify(_USER_LIST_NOTIFY, self._encode_user_list())
                return b""

            if self.v2:
                if uuid != _V2_WRITE or len(data) < 5:
                    raise ValueError(f"Unexpected P2 write to {uuid}: {data.hex()}")
                mux_type = struct.unpack("<I", data[:4])[0]
                body = data[4:]
                if mux_type == 1:
                    self._apply_motor(body, notify)
                elif mux_type == 2:
                    self._apply_led(body, notify)
                else:
                    raise ValueError(f"Unknown P2 mux header: {mux_type}")
                return b""

            if uuid == _MOTOR_V1_WRITE:
                self._apply_motor(data, notify)
                return b""
            if uuid == _LED_WRITE:
                self._apply_led(data, notify)
                return b""
            raise ValueError(f"Unexpected P1 write to {uuid}: {data.hex()}")

        raise ValueError(f"Unexpected action {action} on {uuid}")

    def _apply_motor(self, body: bytes, notify: Notify) -> None:
        if len(body) != 1 or body[0] not in (0x00, 0x01, 0x02):
            raise ValueError(f"Invalid motor payload: {body.hex()}")
        cmd = body[0]
        if cmd == 0x01:
            self.motion_code = _MOTION_OPENING
            self.pos_pct = min(100, self.pos_pct + 10)
        elif cmd == 0x02:
            self.motion_code = _MOTION_CLOSING
            self.pos_pct = max(0, self.pos_pct - 10)
        else:
            self.motion_code = _MOTION_CLOSED if self.pos_pct <= 0 else _MOTION_OPEN
        self._event_ts += 1
        # Event Log Type 2 (15 bytes): >IHB (ts, type=2, arg_len=8) + args[0..7]
        # args[1]=motion_code, args[2]=error_code (0=NONE), args[3]=raw_pos_pct
        pkt = struct.pack(">IHB", self._event_ts, 2, 8) + bytes(
            (0x00, self.motion_code & 0xFF, 0x00, self.pos_pct & 0xFF, 0, 0, 0, 0)
        )
        notify(_EVENT_LOG_NOTIFY, pkt)

    def _apply_led(self, body: bytes, notify: Notify) -> None:
        if len(body) < 2:
            raise ValueError(f"Short LED payload: {body.hex()}")
        op = body[0]
        if op == 0x01 and len(body) == 3:
            ch, st = body[1], body[2]
            if st not in (0, 1) or ch not in (0, 1, 2, 3, 0xFF):
                raise ValueError(f"Invalid LED power payload: {body.hex()}")
            targets = _CH_ORDER if ch == 0xFF else (ch,)
            for t in targets:
                self.channels[t][0] = st
        elif op == 0x02 and len(body) == 3:
            ch, br = body[1], body[2]
            if not 0 <= br <= 100 or ch not in (0, 1, 2, 3, 0xFF):
                raise ValueError(f"Invalid LED brightness payload: {body.hex()}")
            targets = _CH_ORDER if ch == 0xFF else (ch,)
            for t in targets:
                self.channels[t][1] = br
                if self.encoding == "none":
                    self.channels[t][0] = 1 if br > 0 else 0
        elif op == 0x03 and len(body) == 2 and body[1] in (0, 1):
            self.color_index = body[1]
        elif op == 0x04 and len(body) == 5 and body[1] == 0x02:
            self.color_index = 2
            self.palette[2] = (body[2], body[3], body[4])
        else:
            raise ValueError(f"Invalid compact LED payload: {body.hex()}")
        notify(_LED_STATUS, self._encode_led_status())

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        reasons = {
            "Contract Test Bed does not support bed sections.": "Stagehands units have one motor axis and no bed sections.",
            "Contract Test Bed does not support memory presets.": "Stagehands units have no memory presets.",
            "Contract Test Bed does not support raw writes.": "Stagehands commands use typed encoders.",
            "Contract Test Bed does not support timed movement.": "Stagehands motion is single-shot without timed holds.",
        }
        return reasons.get(detail)


def build(route: Route) -> Recipe | None:
    if route.bed_type != "stagehands" or route.variant not in ("ceily", "wally"):
        return None
    opts = route.receiver_options
    v2 = bool(opts.get("v2", False))
    services = route.layout.get("services", {})
    if v2 and _V2_WRITE not in services.get(_V2_SERVICE, ()):
        return None
    if not v2 and _MOTOR_V1_WRITE not in services.get(_MOTOR_V1_SERVICE, ()):
        return None

    bed = StagehandsBed(
        model=route.variant,
        v2=v2,
        fw_rev=str(opts.get("fw_rev", "v2.1.0-abc123-p2")),
        serial=str(opts.get("serial", "CEILY-0001")),
        led_23b=bool(opts.get("led_23b", True)),
        initial_pos_pct=int(opts.get("initial_pos_pct", 100)),
        notify_only_status=bool(opts.get("notify_only_status", False)),
    )
    cover_key = "lift" if route.variant == "ceily" else "wall_bed"
    extra: dict[str, Description] = {
        "lights:off_then_on": steps(method("lights_off"), method("lights_on")),
        "lights:off_then_rgb": steps(
            method("lights_off"), method("lights_on_rgb", (17, 34, 51), None)
        ),
        "lights:level_zero": method("set_light_level", 0),
        "lights:level_75": method("set_light_level", 75),
        "lights:custom_rgb": method("set_light_color", (17, 34, 51)),
        "zone:main_off": set_value("switch", "stagehands_main_light", False),
        "zone:main_on": set_value("switch", "stagehands_main_light", True),
        "zone:main_brightness": set_value("number", "stagehands_main_light_brightness", 65),
        "zone:mood_off": set_value("switch", "stagehands_mood_light", False),
        "zone:mood_brightness": set_value("number", "stagehands_mood_light_brightness", 55),
        "mood:warm": set_value("select", "stagehands_mood_preset", "warm"),
        "mood:white": set_value("select", "stagehands_mood_preset", "white"),
        "mood:custom": set_value("select", "stagehands_mood_preset", "custom"),
        "refresh_status": press("stagehands_refresh_status"),
        "register_user": method("register_user", "Alice"),
    }
    if route.variant == "ceily":
        extra["zone:head_off"] = set_value("switch", "stagehands_head_light", False)
        extra["zone:head_brightness"] = set_value("number", "stagehands_head_light_brightness", 45)

    return Recipe(
        bed,
        finite=FiniteProbe(cover(cover_key, "open"), 5, 3),
        extra=extra,
    )
