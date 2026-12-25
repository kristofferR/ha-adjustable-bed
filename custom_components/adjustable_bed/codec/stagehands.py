"""Stagehands (Ceily and Wally) BLE wire codec.

Covers both wire transports proven by Stagehands 1.0.0 (12):

- **P1 (legacy direct):** single-byte motor commands (``00`` Stop, ``01`` Open,
  ``02`` Close) written to ``0000ff21`` and 2–5 byte compact LED commands
  written to ``07ecc81b...0001``.
- **P2 (v2 multiplexed):** motor commands prefixed with little-endian uint32
  ``1`` (``01 00 00 00 <op>``) and compact LED payloads prefixed with
  little-endian uint32 ``2`` (``02 00 00 00 <payload>``) on unified control
  characteristic ``c09827c2``, gated by HMAC-SHA256 challenge-response
  authentication when characteristics ``0403`` and ``0404`` are present.

All writes use write-with-response (``WRITE_TYPE_DEFAULT``) and carry no frame
checksum.
"""

from __future__ import annotations

import hashlib
import hmac
import struct
from collections.abc import Mapping
from enum import IntEnum, StrEnum
from typing import Final, NamedTuple

# ---- GATT Service and Characteristic UUIDs ----

MOTOR_V1_SERVICE: Final = "0000ff20-0000-1000-8000-00805f9b34fb"
MOTOR_V1_WRITE: Final = "0000ff21-0000-1000-8000-00805f9b34fb"

LED_SERVICE: Final = "07ecc81b-b952-47e6-a1f1-0999577f0000"
LED_WRITE: Final = "07ecc81b-b952-47e6-a1f1-0999577f0001"
LED_STATUS: Final = "07ecc81b-b952-47e6-a1f1-0999577f0002"

UNIFIED_V2_SERVICE: Final = "1444862b-b565-4e67-bea3-ca66bfb0f22c"
UNIFIED_V2_WRITE: Final = "c09827c2-96ac-428d-a8b7-16a40c531f19"

AUTH_USER_SERVICE: Final = "cc9762a6-bbb7-4b21-b2e2-153059030400"
USER_NAME_WRITE: Final = "cc9762a6-bbb7-4b21-b2e2-153059030401"
USER_LIST_NOTIFY: Final = "cc9762a6-bbb7-4b21-b2e2-153059030402"
AUTH_NONCE_READ: Final = "cc9762a6-bbb7-4b21-b2e2-153059030403"
AUTH_HMAC_WRITE: Final = "cc9762a6-bbb7-4b21-b2e2-153059030404"
AUTH_STATUS_READ: Final = "cc9762a6-bbb7-4b21-b2e2-153059030405"

EVENT_LOG_SERVICE: Final = "cc9762a6-bbb7-4b21-b2e2-153059032200"
EVENT_LOG_NOTIFY: Final = "cc9762a6-bbb7-4b21-b2e2-153059032201"

DEVICE_STATUS_SERVICE: Final = "501a8cf5-98a7-4370-bb97-632c84910000"
DEVICE_STATUS: Final = "501a8cf5-98a7-4370-bb97-632c84910001"

DIS_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
DIS_SERIAL: Final = "00002a25-0000-1000-8000-00805f9b34fb"
DIS_FW_REV: Final = "00002a26-0000-1000-8000-00805f9b34fb"

# Out-of-scope Wi-Fi characteristic kept solely for diagnostic read exclusion and redaction.
WIFI_SERVICE: Final = "0000ff00-0000-1000-8000-00805f9b34fb"
WIFI_CHAR: Final = "0caaae86-33a2-4f8e-93d2-4de5c6a900af"

MANUFACTURER_ID: Final = 0xFFFF
HMAC_KEY: Final = b"v2istheanswer"
AUTH_NONCE_LEN: Final = 16
MAX_USER_NAME_BYTES: Final = 32
DEFAULT_CUSTOM_MOOD_RGB: Final[tuple[int, int, int]] = (255, 128, 77)  # 0xFFFF804D

_V2_MOTOR_HEADER: Final = struct.pack("<I", 1)
_V2_LED_HEADER: Final = struct.pack("<I", 2)
_LED_STATE_OFF_MODES: Final = frozenset({0, 3, 5})


class MotorCommand(IntEnum):
    """Single-shot motor opcodes."""

    STOP = 0x00
    OPEN = 0x01
    CLOSE = 0x02


class LightChannel(IntEnum):
    """Wire channel IDs for compact LED commands."""

    MOOD = 0x00
    DIRECT = 0x01
    CEILING = 0x02
    HEAD = 0x03
    ALL = 0xFF


class MoodPreset(IntEnum):
    """Wire-reachable opcode 0x03 mood preset tabs."""

    WHITE = 0x00
    WARM = 0x01


class LedOnOffEncoding(StrEnum):
    """Firmware-selected LED power encoding from DIS 0x2A26."""

    LED_STATE = "led_state"
    ON_BIT = "on_bit"
    NONE = "none"

    @property
    def supports_explicit_on_off(self) -> bool:
        """Whether firmware supports explicit on/off bytes (``A0.J``)."""
        return self is not LedOnOffEncoding.NONE


class PairingMode(StrEnum):
    """Advertisement manufacturer-data (0xFFFF) pairing mode flag."""

    LEGACY = "legacy"
    PAIRING_ACTIVE = "pairing_active"
    LOCKED = "locked"


class MotionCode(IntEnum):
    """Motion state values reported in Device Status TLV and Event Log Type 2."""

    CLOSED = 0
    OPEN = 1
    CLOSING = 2
    OPENING = 3


class ErrorCode(IntEnum):
    """Device error codes reported in Event Log Type 2 (``args[2]``)."""

    NONE = 0x00
    NOT_INITIALIZED = 0x01
    DEVICE_ERROR = 0x02
    TORQUE_OUTLIER = 0x03
    OBJECT_DETECTED = 0x04
    ESTOP_ACTIVATED = 0x05
    MAX_TORQUE_EXCEEDED = 0x06
    WALLY_START_ENV_ERROR = 0x20
    WALLY_SLIP_OCCURED = 0x21
    WALLY_TOF_ANGLE_ERROR = 0x22


class FirmwareInfo(NamedTuple):
    """Parsed DIS Firmware Revision string (0x2A26)."""

    raw: str
    version: tuple[int, int, int] | None
    protocol_version: int | None
    encoding: LedOnOffEncoding


class ChannelStatus(NamedTuple):
    """Decoded status of one LED channel from 07ecc81b...0002."""

    brightness: int
    raw_mode: int
    is_on: bool


class LedStatus(NamedTuple):
    """Decoded 13-byte or 23-byte LED status frame from 07ecc81b...0002."""

    channels: Mapping[LightChannel, ChannelStatus]
    color_index: int
    mood_rgb: tuple[int, int, int] | None


class DeviceStatus(NamedTuple):
    """Decoded initial position and motion status from 501a8cf5...0001 TLV."""

    motion_code: int
    raw_pos_pct: int
    position_ratio: float


class EventNotification(NamedTuple):
    """Decoded live event notification from cc9762a6...2201 (>= 15 bytes)."""

    timestamp_s: int
    event_type: int
    arg_len: int
    motion_code: int | None = None
    error_code: int | None = None
    raw_pos_pct: int | None = None
    position_ratio: float | None = None
    estop: bool = False


class RegisteredUser(NamedTuple):
    """One registered user entry from cc9762a6...0402 TLV."""

    name: str
    mac: str
    is_active: bool
    timestamp_s: int


def clamp_pct(value: int) -> int:
    """Clamp an integer percentage to 0..100."""
    return max(0, min(100, int(value)))


def mux_motor(action: MotorCommand, *, v2: bool = False) -> bytes:
    """Encode a motor command for P1 (1 byte) or P2 (LE32(1) + 1 byte)."""
    raw = bytes((int(action),))
    return _V2_MOTOR_HEADER + raw if v2 else raw


def mux_led(payload: bytes, *, v2: bool = False) -> bytes:
    """Apply the P2 LE32(2) LED channel prefix when ``v2`` is active."""
    return _V2_LED_HEADER + payload if v2 else payload


def led_power(channel: LightChannel, is_on: bool, *, v2: bool = False) -> bytes:
    """Encode a single compact LED on/off command (``01 <ch> <00|01>``)."""
    return mux_led(bytes((0x01, int(channel), 0x01 if is_on else 0x00)), v2=v2)


def led_brightness(channel: LightChannel, pct: int, *, v2: bool = False) -> bytes:
    """Encode a single compact LED brightness command (``02 <ch> <00..64>``)."""
    return mux_led(bytes((0x02, int(channel), clamp_pct(pct))), v2=v2)


def led_mood_preset(preset: MoodPreset, *, v2: bool = False) -> bytes:
    """Encode a mood color preset command (``03 00`` White or ``03 01`` Warm)."""
    return mux_led(bytes((0x03, int(preset))), v2=v2)


def led_mood_rgb(r: int, g: int, b: int, *, v2: bool = False) -> bytes:
    """Encode a custom mood RGB command (``04 02 R G B``)."""
    return mux_led(bytes((0x04, 0x02, r & 0xFF, g & 0xFF, b & 0xFF)), v2=v2)


def all_lights_power_frames(
    channels: tuple[LightChannel, ...],
    is_on: bool,
    *,
    explicit_on_off: bool,
    brightness_before_off: Mapping[LightChannel, int] | None = None,
    v2: bool = False,
) -> tuple[bytes, ...]:
    """Build the ``A0.U`` all-lights power/restore sequence for explicit or ``NONE`` firmware."""
    if explicit_on_off:
        return (led_power(LightChannel.ALL, is_on, v2=v2),)
    if not is_on:
        return (led_brightness(LightChannel.ALL, 0, v2=v2),)
    saved = brightness_before_off or {}
    levels = {
        ch: (clamp_pct(saved[ch]) if ch in saved and saved[ch] > 0 else 100)
        for ch in channels
    }
    frames: list[bytes] = []
    unique_levels = set(levels.values())
    if len(unique_levels) == 1:
        frames.append(led_brightness(LightChannel.ALL, next(iter(unique_levels)), v2=v2))
    else:
        for ch in channels:
            frames.append(led_brightness(ch, levels[ch], v2=v2))
    frames.append(led_power(LightChannel.ALL, True, v2=v2))
    return tuple(frames)


def all_lights_brightness_frames(
    checked_channels: tuple[LightChannel, ...],
    pct: int,
    prior: Mapping[LightChannel, tuple[bool, int]],
    *,
    explicit_on_off: bool,
    v2: bool = False,
) -> tuple[bytes, ...]:
    """Build ``DeviceControlViewModel.w`` all-lights brightness frames."""
    level = clamp_pct(pct)
    if level == 0:
        if explicit_on_off:
            return (led_power(LightChannel.ALL, False, v2=v2),)
        return (led_brightness(LightChannel.ALL, 0, v2=v2),)
    needs_on = any(
        (info := prior.get(ch)) is None or not info[0] or info[1] <= 0
        for ch in checked_channels
    )
    frames = [led_brightness(LightChannel.ALL, level, v2=v2)]
    if needs_on:
        frames.append(led_power(LightChannel.ALL, True, v2=v2))
    return tuple(frames)


def channel_brightness_frames(
    targets: tuple[LightChannel, ...],
    pct: int,
    prior: Mapping[LightChannel, tuple[bool, int]],
    *,
    explicit_on_off: bool,
    v2: bool = False,
) -> tuple[bytes, ...]:
    """Build ``LightSettingViewModel`` (``r5/Y2 -> r5/X2``) per-target brightness frames."""
    level = clamp_pct(pct)
    frames: list[bytes] = []
    for ch in targets:
        if level == 0:
            if explicit_on_off:
                frames.append(led_power(ch, False, v2=v2))
            else:
                frames.append(led_brightness(ch, 0, v2=v2))
        else:
            frames.append(led_brightness(ch, level, v2=v2))
            info = prior.get(ch)
            if info is None or not info[0] or info[1] <= 0:
                frames.append(led_power(ch, True, v2=v2))
    return tuple(frames)


def auth_hmac(serial: str, nonce: bytes) -> bytes:
    """Compute the 32-byte V2 authentication HMAC-SHA256 response."""
    if len(nonce) != AUTH_NONCE_LEN:
        raise ValueError(f"Stagehands auth nonce must be {AUTH_NONCE_LEN} bytes, got {len(nonce)}")
    mac = hmac.new(HMAC_KEY, digestmod=hashlib.sha256)
    mac.update(serial.encode("utf-8"))
    mac.update(nonce)
    return mac.digest()


def encode_user_name(name: str) -> bytes:
    """Encode a registration user name as UTF-8, truncated to 32 bytes."""
    return name.encode("utf-8")[:MAX_USER_NAME_BYTES]


def _trim_control_and_nul(text: str) -> str:
    start = 0
    end = len(text)
    while start < end and (ord(text[start]) <= 0x20 or text[start] == "\x00"):
        start += 1
    while end > start and (ord(text[end - 1]) <= 0x20 or text[end - 1] == "\x00"):
        end -= 1
    return text[start:end]


def parse_serial(raw: bytes | str) -> str:
    """Decode and trim DIS 0x2A25 serial number for V2 HMAC input."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else raw
    return _trim_control_and_nul(text)


def parse_firmware_revision(raw: bytes | str) -> FirmwareInfo:
    """Parse DIS 0x2A26 ``<version>-<gitHash>-p<protocolVersion>`` into ``LedOnOffEncoding``."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else raw
    cleaned = _trim_control_and_nul(text)
    parts = [part for part in cleaned.split("-") if part]
    ver_str = parts[0] if parts else ""
    if ver_str.startswith(("v", "V")):
        ver_str = ver_str[1:]
    proto_ver: int | None = None
    for part in parts[1:]:
        if part.startswith(("p", "P")) and part[1:].isascii() and part[1:].isdigit():
            proto_ver = int(part[1:])
            break
    nums = ver_str.split(".")
    version: tuple[int, int, int] | None = None
    if len(nums) == 3 and all(n.isascii() and n.isdigit() for n in nums):
        version = (int(nums[0]), int(nums[1]), int(nums[2]))
    if version is None or version[0] >= 2:
        encoding = LedOnOffEncoding.LED_STATE
    elif version >= (1, 0, 8):
        encoding = LedOnOffEncoding.ON_BIT
    else:
        encoding = LedOnOffEncoding.NONE
    return FirmwareInfo(
        raw=cleaned,
        version=version,
        protocol_version=proto_ver,
        encoding=encoding,
    )


def parse_led_status(data: bytes, encoding: LedOnOffEncoding) -> LedStatus | None:
    """Parse a 13-byte or 23-byte LED status payload from ``07ecc81b...0002``."""
    if len(data) < 13:
        return None
    scale_255 = len(data) == 23

    def decode_channel(br_idx: int, mode_idx: int) -> ChannelStatus:
        raw_br = data[br_idx]
        raw_mode = data[mode_idx]
        brightness = int(raw_br * 100 / 255) if scale_255 else raw_br
        if encoding is LedOnOffEncoding.LED_STATE:
            is_on = raw_mode not in _LED_STATE_OFF_MODES
        elif encoding is LedOnOffEncoding.ON_BIT:
            is_on = (raw_mode & 0x80) != 0
        else:
            is_on = brightness > 0
        return ChannelStatus(brightness=brightness, raw_mode=raw_mode, is_on=is_on)

    channels: dict[LightChannel, ChannelStatus] = {
        LightChannel.MOOD: decode_channel(1, 2),
        LightChannel.DIRECT: decode_channel(4, 5),
        LightChannel.CEILING: decode_channel(7, 8),
        LightChannel.HEAD: decode_channel(10, 11),
    }
    color_index = data[12]
    mood_rgb: tuple[int, int, int] | None = None
    if 0 <= color_index <= 2:
        base = 13 + color_index * 3
        if base + 2 < len(data):
            mood_rgb = (data[base], data[base + 1], data[base + 2])
    return LedStatus(channels=channels, color_index=color_index, mood_rgb=mood_rgb)


def parse_device_status_tlv(data: bytes, *, inverted: bool) -> DeviceStatus | None:
    """Parse Device Status TLV (``501a8cf5...0001``), taking the last valid tag 1 or 2."""
    if len(data) < 2 or data[0] != 1:
        return None
    count = data[1]
    pos = 2
    motion: int | None = None
    raw_pos: int | None = None
    for _ in range(count):
        if pos + 2 > len(data):
            break
        tag = data[pos]
        length = data[pos + 1]
        val_start = pos + 2
        val_end = val_start + length
        if val_end > len(data):
            break
        if tag in (1, 2) and length >= 3:
            motion = data[val_start]
            raw_pos = data[val_start + 2]
        pos = val_end
    if motion is None or raw_pos is None:
        return None
    clamped = clamp_pct(raw_pos)
    ratio = round(1.0 - clamped / 100.0 if inverted else clamped / 100.0, 4)
    return DeviceStatus(motion_code=motion, raw_pos_pct=clamped, position_ratio=ratio)


def parse_event_notification(data: bytes, *, inverted: bool) -> EventNotification | None:
    """Parse a live Event Log notification (``cc9762a6...2201``, >= 15 bytes)."""
    if len(data) < 15:
        return None
    timestamp_s = struct.unpack_from(">I", data, 0)[0]
    event_type = struct.unpack_from(">H", data, 4)[0]
    arg_len = data[6]
    args = data[7:15]
    if event_type == 2:
        motion = args[1]
        error = args[2]
        raw_pos = args[3]  # Unsigned byte 0..255, unclamped in d5/d0.
        ratio = round(1.0 - raw_pos / 100.0 if inverted else raw_pos / 100.0, 4)
        return EventNotification(
            timestamp_s=timestamp_s,
            event_type=event_type,
            arg_len=arg_len,
            motion_code=motion,
            error_code=error,
            raw_pos_pct=raw_pos,
            position_ratio=ratio,
            estop=error == ErrorCode.ESTOP_ACTIVATED,
        )
    if event_type == 10:
        return EventNotification(
            timestamp_s=timestamp_s,
            event_type=event_type,
            arg_len=arg_len,
            estop=True,
        )
    return EventNotification(
        timestamp_s=timestamp_s,
        event_type=event_type,
        arg_len=arg_len,
    )


def parse_user_list_tlv(data: bytes) -> tuple[RegisteredUser, ...]:
    """Parse the Registered User List TLV notification (``cc9762a6...0402``)."""
    users: list[RegisteredUser] = []
    idx = 0
    while idx + 2 <= len(data):
        if data[idx] != 0x01:
            break
        name_len = data[idx + 1]
        idx += 2
        if idx + name_len + 11 > len(data):
            break
        name = data[idx : idx + name_len].decode("utf-8", errors="replace")
        idx += name_len
        mac = ":".join(f"{b:02X}" for b in data[idx : idx + 6])
        idx += 6
        is_active = data[idx] != 0
        idx += 1
        timestamp_s = struct.unpack_from("<I", data, idx)[0]
        idx += 4
        users.append(
            RegisteredUser(name=name, mac=mac, is_active=is_active, timestamp_s=timestamp_s)
        )
    return tuple(users)


def parse_pairing_mode(manufacturer_data: bytes | None) -> PairingMode:
    """Decode the 0xFFFF manufacturer-data pairing mode byte."""
    if not manufacturer_data:
        return PairingMode.LEGACY
    first = manufacturer_data[0]
    if first == 0x01:
        return PairingMode.PAIRING_ACTIVE
    if first == 0x00:
        return PairingMode.LOCKED
    return PairingMode.LEGACY
