"""Ergo Wellness 1.0.0 (2), the inline remote and B004 reply shapes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, TypeGuard

from ..codec import keeson as codec

SCAN_NAME: Final = "KSWF19S"
BED_ID_PREFIX: Final = "KSWF"
HOLD_MS: Final = 200
TAP_MS: Final = 1000
CONNECT_WAIT: Final = 0.3
INDICATION_WAIT: Final = 0.1
APP_MTU: Final = 260
APP_SPLIT_BYTES: Final = 260

HELD: Final = {
    "head_up": 0x01,
    "head_down": 0x02,
    "foot_up": 0x04,
    "foot_down": 0x08,
    "head_out": 0x10,
    "head_in": 0x20,
    "waist_out": 0x40,
    "waist_in": 0x80,
}
CLICK: Final = {
    "head_massage": 0x800,
    "massage_clock": 0x200,
    "foot_massage": 0x400,
    "light": 0x20000,
    "memory_1": 0x2000,
    "zero_g": 0x1000,
    "memory_2": 0x4000,
    "memory_3": 0x10000,
    "flat": 0x8000000,
}
TIMED_MODES: Final = {"circulation": 0x20000000, "sleep": 0x10000000, "relax": 0x08020000}
DURATIONS: Final = {"massage": (8, 16, 60), "motion_light": (9, 17, 30)}
_TIMER_MODES: Final = {f"0x{word:08x}": mode for mode, word in TIMED_MODES.items()}
_TELEMETRY_REQUIRED: Final = frozenset({"si", "lb", "hr", "br"})
_TELEMETRY_FIELDS: Final = _TELEMETRY_REQUIRED | {"bm", "sn"}


@dataclass(frozen=True, slots=True)
class TimedMode:
    mode: str
    seconds: int


@dataclass(frozen=True, slots=True)
class SleepReading:
    side: int
    occupied: bool
    heart_rate: int
    breathing_rate: int
    # The live views count a movement for each in-bed sample whose ``bm`` is 4.
    movement: bool = False


# BedDiagnosticTestActivity: 1 <= chkStatu < 49152 runs the self-check, and
# 49152 or more ends a running one.
SELF_CHECK_DONE: Final = 49152


def _int32(value: object) -> TypeGuard[int]:
    return type(value) is int and -(2**31) <= value < 2**31


def _is_timer_reply(data: Mapping[str, object]) -> bool:
    key = data.get("key")
    return (
        data.keys() == {"key", "timer"}
        and isinstance(key, str)
        and key in _TIMER_MODES
        and _int32(data["timer"])
    )


def is_timer_capture_reply(envelope: Mapping[str, object]) -> bool:
    """Allow only the timer fields in the frozen reply examples into a capture."""
    data = envelope.get("data")
    return envelope.keys() == {"data"} and isinstance(data, dict) and _is_timer_reply(data)


def reply_shape(payload: bytes) -> Literal["timer", "telemetry"] | None:
    """Identify the two reply shapes used by the diagnostic counters."""
    match decode_reply(payload):
        case TimedMode():
            return "timer"
        case SleepReading():
            return "telemetry"
        case None:
            return None


def decode_reply(payload: bytes, *, single_sleeper: bool = False) -> TimedMode | SleepReading | None:
    """Consume one complete indication, keeping timer and sleep samples distinct."""
    try:
        envelope = codec.parse_json_indication(payload, require_unique_keys=True)
    except RecursionError:
        return None
    if envelope is None or envelope.keys() - {"data", "di", "dt", "ts"}:
        return None
    if (
        ("di" in envelope and not isinstance(envelope["di"], str))
        or ("dt" in envelope and not _int32(envelope["dt"]))
        or ("ts" in envelope and type(envelope["ts"]) is not int)
    ):
        return None
    data = envelope.get("data")
    if not isinstance(data, dict):
        return None
    if _is_timer_reply(data):
        return TimedMode(_TIMER_MODES[data["key"]], data["timer"])
    required = _TELEMETRY_REQUIRED - {"si"} if single_sleeper else _TELEMETRY_REQUIRED
    if not required <= data.keys() <= _TELEMETRY_FIELDS:
        return None
    if not all(_int32(value) for value in data.values()):
        return None
    side = data.get("si", 0)
    if not single_sleeper and side not in (0, 1):
        return None
    occupied = data["lb"] == 0
    return SleepReading(
        side, occupied, data["hr"], data["br"], movement=occupied and data.get("bm") == 4
    )


def self_check_status(payload: bytes) -> int | None:
    """Read ``chkStatu`` from a self-check indication (BedDiagnosticTestBean)."""
    try:
        data = codec.parse_json_indication(payload, require_unique_keys=True)
    except RecursionError:
        return None
    status = None if data is None else data.get("chkStatu")
    return status if _int32(status) else None


def known_bed_id(value: object) -> str | None:
    """Keep the supplied ID verbatim after checking the app's ID prefix."""
    if (
        isinstance(value, str)
        and value.startswith(BED_ID_PREFIX)
        and value.strip() not in (BED_ID_PREFIX, SCAN_NAME)
        and value.isprintable()
    ):
        return value
    return None


def matches_id(device_id: str, advertised_name: str | None) -> bool:
    return bool(
        advertised_name
        and not advertised_name.lower().startswith("smart_dfu")
        and device_id in advertised_name
    )


def remote_frame(action: str, device_id: str) -> bytes:
    """Encode the separate held, click, release and timed-mode envelopes."""
    if action in TIMED_MODES:
        fields: dict[str, int | str] = {"key": f"{TIMED_MODES[action]:08x}", "km": 2}
    else:
        if action in HELD:
            word, ctrm, keykt, km = HELD[action], 0, 1, 5
        elif action == "release":
            word, ctrm, keykt, km = 0, 0, 0, 1
        else:
            word, ctrm, keykt, km = CLICK[action], 1, 0, 1
        fields = {"ctrm": ctrm, "key": f"{word:08x}", "keykt": keykt, "km": km}
    return codec.json_packet(2, fields, device_id, gson=True)


def self_check_frame(device_id: str) -> bytes:
    """The diagnostic screen uses JSONObject insertion order, unlike remote buttons."""
    return json.dumps(
        {"code": 4, "dvid": device_id, "cmd": {"key": "00400000", "km": 2}},
        separators=(",", ":"), ensure_ascii=False,
    ).encode()


def duration_frame(setting: str, minutes: int, device_id: str) -> bytes:
    """Convert the chosen whole minute to the app's wire seconds."""
    code, command, maximum = DURATIONS[setting]
    if type(minutes) is not int or not 1 <= minutes <= maximum:
        raise ValueError("Duration outside the app's range")
    return codec.json_packet(
        code,
        {"bright": 0, "cmd": command, "dummy": 0, "key": "00000000", "massagT": 60 * minutes},
        device_id,
        gson=True,
    )


def brightness_frame(progress: int, device_id: str) -> bytes:
    """Encode the app's inverted, truncated slider value without changing power."""
    if type(progress) is not int or not 0 <= progress <= 100:
        raise ValueError("Brightness outside the app's range")
    return codec.json_packet(
        10,
        {
            "B": 0,
            "G": 0,
            "R": 0,
            "bright": 255 - 5 * progress // 2,
            "cmd": 187,
            "dummy": 0,
            "key": "00000000",
        },
        device_id,
        gson=True,
    )
