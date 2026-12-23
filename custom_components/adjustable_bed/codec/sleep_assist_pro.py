"""Sleep Assist Pro 1.1.3 carriers and remote feedback."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final, Literal

from . import keeson, sleep_assistant

Route = Literal["p1", "p2", "p3", "p4", "p5"]

# The app's key switches differ even when their outer carriers match another app.
_ONE_BITS: Final = frozenset(1 << bit for bit in range(32))
_P2_KEYS: Final = {0, 80, 160, 192, 240, 69632, 134221824, 1207959552, 1610612736} | (
    _ONE_BITS - {1 << bit for bit in (18, 19, 20, 21, 22, 28, 29)}
)
_P3_KEYS: Final = {0, 9, 1610612736} | (
    _ONE_BITS - {1 << bit for bit in (18, 19, 20, 21, 22, 26, 28, 30)}
)
_P5_KEYS: Final = {0, 134348800} | (_ONE_BITS - {1 << bit for bit in (28, 29)})
_JSON_MOVEMENT: Final = {1, 2, 4, 8, 16, 32, 64, 80, 128, 160}

WRITE_CHUNK_SIZE: Final = 20
MCU_CAPACITY_QUERY: Final = b"AA0100090022E0F7FF1F01DD55"


def key(route: Route, word: int, device_id: str = "", *, epoch_seconds: int = 0) -> bytes:
    """Encode the selected route's key, including its own switch fallback."""
    word &= 0xFFFFFFFF
    match route:
        case "p1":
            return keeson.frame(word, header=0xE6, side=0)
        case "p2":
            return keeson.p2(word if word in _P2_KEYS else 0)
        case "p3":
            if word in (9, 1610612736):
                # These composite switch cases are specific to Pro.
                body = b"\xaa\x03\x00\x0a\x00\x04\x01" + word.to_bytes(4, "little")
                return body + bytes((keeson.checksum(body[5:]), 0xF3, 0x55))
            return sleep_assistant.instruction(word if word in _P3_KEYS else 0)
        case "p4":
            cmd: dict[str, int | str] = {"key": f"{word:08x}", "km": 1}
            if word in _JSON_MOVEMENT:
                cmd.update(keykt=1, km=5)
            elif word:
                cmd["ctrm"] = 1
                if word in (0x40000000, 0x80000000):
                    cmd["km"] = 6
            return keeson.json_packet(2, cmd, device_id)
        case "p5":
            mask = word if word in _P5_KEYS else 0
            body = b"\xaa\x01\x08\x05\x01" + mask.to_bytes(4, "little") + b"\0"
            checked = body + bytes((keeson.checksum(body[3:]),))
            envelope = {
                "cmd": keeson.checked(checked).hex().upper(),
                "id": device_id,
                "ts": epoch_seconds,
                "type": 12,
            }
            return json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode()


def release(route: Route, device_id: str = "") -> bytes | None:
    """The held-motion follow-up, which is a status request on P2."""
    if route == "p5":
        return None
    if route == "p2":
        return keeson.STATUS_QUERY
    return key(route, 0, device_id)


@dataclass(frozen=True, slots=True)
class Feedback:
    lamp: bool | None = None
    timer_minutes: int | None = None
    brightness: int | None = None


def composite_feedback(data: bytes) -> tuple[bool | None, int | None]:
    """Decode the sleep routine and massage timer from the original callback."""
    active = None
    if len(data) > 22 and data[2:4] == b"\x10\x9c":
        active = data[17] >> 4 > 5
    elif len(data) > 30 and data[13:15] == b"\x10\x9c":
        active = data[28] >> 4 > 5
    if len(data) > 44 and data[23:25] == b"\xdd\xee" and data[26] == 1:
        timer = data[39]
    elif len(data) > 32 and data[2:4] == b"\x04\x9d":
        timer = data[27]
    else:
        timer = None
    return active, {0xFF: 0, 1: 10, 2: 20, 3: 30}.get(timer) if timer is not None else None


@dataclass(frozen=True, slots=True)
class AntiSnoreSettings:
    sensitivity: str
    trigger: tuple[int, int, int, int]


def anti_snore_settings(data: bytes) -> AntiSnoreSettings | None:
    if len(data) != 18 or data[0] != 0x84:
        return None
    level = data[2]
    if 1 <= level <= 3:
        return AntiSnoreSettings(
            ("high", "medium", "low")[level - 1],
            (data[15], data[5 + level], data[8 + level], level),
        )
    return AntiSnoreSettings("off", (data[15], 0, 0, level))


def anti_snore_parameters(
    level: int, intensity: int, samples: int, period: int, movement: int
) -> bytes:
    """Build the Pro settings write, whose sensitivity offsets differ from Sleep Assist."""
    parts = bytearray(14)
    checksum = 114
    if level:
        parts[level - 1] = intensity
        parts[level + 2] = samples
        parts[level + 5] = movement
        parts[12] = period
        checksum -= level + intensity + samples + period + movement
    # The app copies each checksum character separately into a zeroed buffer.
    check = f"{checksum & 0xFF:X}".encode().ljust(2, b"\0")
    return f"7815{level:02d}{parts.hex().upper()}".encode() + check


def extended_alarm(
    slot: int, hour: int, minute: int, position: int, week_mask: int,
    lamp_mode: int = 0, lamp_minutes: int = 0,
) -> bytes:
    detail = "6430" if position == 0x90 else "0000"
    return sleep_assistant.ascii_frame(
        f"7B09{slot:02d}{hour:02X}{minute:02X}00{position:02X}{week_mask:02X}"
        f"{lamp_mode}1{detail}{lamp_minutes:02X}"
    )


def clear_extended_alarm(slot: int) -> bytes:
    return sleep_assistant.ascii_frame(f"7B09{slot:02d}" + "00" * 9)


@dataclass(frozen=True, slots=True)
class AlarmRecord:
    """Fields from a P3 legacy reply, which carries no verified slot identity."""

    hour: int
    minute: int
    action_code: int
    week_mask: int
    enabled: bool


def alarm_record(data: bytes) -> AlarmRecord | None:
    """Decode an alarm reply without guessing the meaning of other action codes."""
    if len(data) != 10 or data[0] != 0x83:
        return None
    if data[6] != 0 and (data[3] >= 24 or data[4] >= 60):
        return None
    return AlarmRecord(data[3], data[4], data[6], data[7], data[8] == 1)


def mcu_capacity_marker(data: bytes) -> int | None:
    """Read the capacity marker used by the app's ErgoSportive startup callback."""
    if len(data) == 17 and data[2:4] == b"\x0a\x9f":
        return data[6]
    return None


_TIMER_BANDS: Final = {0: 10, 1: 20, 2: 30, 0xFF: 0}


def _remaining_minutes(seconds: int) -> int:
    """Seconds left as the 10, 20 or 30 minute timer; the app shows one step too many."""
    return (seconds + 599) // 600 * 10 if 0 < seconds <= 1800 else 0


def _base_long(data: bytes) -> Feedback | None:
    if data[0] + 2 != len(data):
        return None
    status = None
    offset = 7
    while offset < len(data):
        tag = data[offset]
        if tag in (0xA9, 0xEE):
            size = 8
        elif tag == 0xA4:
            size = 6
        elif tag == 0xA8:
            size = 11
        elif 0x10 <= tag <= 0x1F:
            size = 19 + 4 * (tag - 0x10)
            if offset + size <= len(data) and status is None:
                ticks = int.from_bytes(data[offset + 4 : offset + 8], "little")
                lamp = bool(data[offset + size - 2] >> 6)
                status = Feedback(lamp, _remaining_minutes(ticks // 100))
        elif 0x20 <= tag <= 0x2F:
            size = 1 + 15 * (tag - 0x20)
        else:
            return None
        if offset + size > len(data):
            return None
        offset += size
    return status


def base_feedback(data: bytes) -> Feedback | None:
    """Decode the P1/P2 remote's lamp state and massage timer band."""
    length = len(data)
    if (
        length == 18
        and data.startswith(b"\xa5\x0b\x0f")
        or length == 16
        and data.startswith(b"\xa5\x0b\x0d")
        or length == 19
    ):
        return Feedback(bool(data[12]), _remaining_minutes(int.from_bytes(data[3:5], "big")))
    if length == 31:
        if data.startswith(b"\x1c\x0b"):
            return Feedback(bool(data[10]), _remaining_minutes(int.from_bytes(data[3:5], "big")))
        return Feedback(timer_minutes=_remaining_minutes(int.from_bytes(data[2:4], "big")))
    if length > 80:
        return _base_long(data)
    if length == 16 and not data[13] & 0x20 or length in (20, 23):
        return Feedback(timer_minutes=_TIMER_BANDS.get(data[15 if length == 23 else 14]))
    return None


def smart_feedback(data: bytes, *, hardware_218: bool) -> Feedback:
    """Use only the common remote parser fields verified for Pro."""
    fields = sleep_assistant.remote_fields(data.hex(), hardware_218)
    lamp = fields.get("light")
    timer = fields.get("timer")
    brightness = fields.get("brightness_logged")
    return Feedback(
        lamp if type(lamp) is bool else None,
        (timer + 1) * 10 if type(timer) is int else None,
        brightness if type(brightness) is int else None,
    )


def smart_massage_timer(data: bytes, *, hardware_218: bool) -> int | None:
    """The 218 remote countdown, including its signed Java parser fallback."""
    if not hardware_218 or len(data) != 22 or data[:2] != b"\xdd\xee" or data[3] != 1:
        return None
    ticks = int.from_bytes(data[11:15], "little")
    if ticks > 0x7FFFFFFF:
        ticks = 0
    return ticks // 100 + bool(data[8] or data[9])
