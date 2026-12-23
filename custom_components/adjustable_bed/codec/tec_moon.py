"""TEC MOON and Shindo: compact JSON text in a fixed 240-byte frame.

Commands are ``{"cmd":...}`` records padded with zero bytes, without a checksum.
The unit acts only once all 240 bytes have arrived. Each reply is one unpadded
JSON object in a single notification.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .json_record import compact_json

SERVICE: Final = "c1457816-ce55-48a1-aa97-42cf9db791e3"
WRITE: Final = "f4320c41-5031-410f-a4c4-83743594b086"
NOTIFY: Final = "eef9b4a7-947d-45dd-9562-622958bd2d2a"
FRAME_SIZE: Final = 240

ONOFF: Final = "V_ONOFF"
INTENSITY_UP: Final = "V_INT_UP"
INTENSITY_DOWN: Final = "V_INT_DOWN"
SPEED_UP: Final = "V_SPEED_UP"
SPEED_DOWN: Final = "V_SPEED_DOWN"
HEAT_STEP: Final = "H_12"
HEAT_OFF: Final = "H_OFF"
ZONES: Final = (1, 2, 3, 4)
# The five programs as STATUS names them.
PROGRAMS: Final = ("select", "wave1", "wave2", "wave3", "pulse")
SELECT: Final = "select"
# Vibration runs in a program neither app knows.
OTHER: Final = "other"


def _frame(cmd: str, *params: str, bare: bool = False) -> bytes:
    record: dict[str, object] = {"cmd": cmd}
    if not bare:
        record["params"] = list(params)
    data = compact_json(record)
    if len(data) > FRAME_SIZE:
        raise ValueError("The command does not fit one frame")
    return data.ljust(FRAME_SIZE, b"\0")


def key(name: str) -> bytes:
    """One press of a remote key."""
    return _frame("KEYP", name)


def program(name: str, *, hold: bool) -> str:
    """The key of a program button; a hold also starts it from off."""
    if name not in PROGRAMS:
        raise ValueError(f"Unknown program {name}")
    return f"V_MODE_{name.upper()}{'_LONG' if hold else ''}"


def zone(number: int, *, hold: bool) -> str:
    """The key of a zone button."""
    if number not in ZONES:
        raise ValueError(f"Unknown zone {number}")
    return f"V_ZONE_{number}{'_LONG' if hold else ''}"


GET_ID: Final = _frame("GETID", bare=True)
VERSION: Final = _frame("VERS")
STATUS: Final = _frame("STATUS")


def check_id(unit_id: str) -> bytes:
    """Present the id the unit gave out while it was being paired."""
    return _frame("CHKID", unit_id)


def valid_id(value: object) -> bool:
    """Whether ``value`` has the shape of an id: 12 hex digits."""
    return (
        isinstance(value, str) and len(value) == 12 and all(c in "0123456789abcdefABCDEF" for c in value)
    )


def private(payload: bytes) -> bool:
    """Whether a captured packet carries the unit's access id."""
    return b'"GETID"' in payload or b'"CHKID"' in payload


@dataclass(frozen=True, slots=True)
class Status:
    """What the unit reports. A missing program or heat level is off."""

    program: str | None = None
    # Zone levels 0-5 in the select program; elsewhere 1 or 0 for on or off.
    # None while vibration is off or when the report cannot be read.
    zones: tuple[int, ...] | None = None
    intensity: int | None = None
    speed: int | None = None
    heat: int = 0
    alarm: int | None = None
    warnings: int | None = None


@dataclass(frozen=True, slots=True)
class UnitId:
    value: str


@dataclass(frozen=True, slots=True)
class IdResult:
    accepted: bool


@dataclass(frozen=True, slots=True)
class Version:
    major: str
    minor: str


@dataclass(frozen=True, slots=True)
class Refused:
    """The unit did not carry out the command it answers."""

    code: str


type Reply = Status | UnitId | IdResult | Version | Refused

_HEAT: Final = {"OFF": 0, "MODE1": 1, "MODE2": 2}


def _level(record: Mapping[str, Any], name: str, low: int, high: int) -> int | None:
    value = record.get(name)
    return value if type(value) is int and low <= value <= high else None


def _status(body: Mapping[str, Any]) -> Status | None:
    heat = body.get("heat")
    level = _HEAT.get(str(heat.get("mode", "OFF"))) if isinstance(heat, dict) else 0
    if level is None:
        return None
    common: dict[str, Any] = {
        "heat": level,
        "alarm": _level(body, "alarm", 0, 2**32 - 1),
        "warnings": _level(body, "warnings", 0, 2**32 - 1),
    }
    vibration = body.get("vbr")
    if not vibration:
        return Status(**common)
    running = [
        name for name in PROGRAMS if isinstance(vibration, dict) and isinstance(vibration.get(name), dict)
    ]
    if len(running) != 1:
        return Status(OTHER, **common)
    name = running[0]
    values = vibration[name]
    if name == SELECT:
        levels = [_level(values, f"z{number}", 0, 5) for number in ZONES]
        zones = tuple(value for value in levels if value is not None)
        return Status(name, zones if len(zones) == len(ZONES) else None, **common)
    # A set bit switches its zone off.
    disabled = _level(values, "zd", 0, 255)
    return Status(
        name,
        None
        if disabled is None
        else tuple(int(not disabled >> index & 1) for index in range(len(ZONES))),
        _level(values, "i", 1, 5),
        _level(values, "s", 1, 3),
        **common,
    )


def parse(data: bytes) -> Reply | None:
    """Read one notification; anything malformed is ignored."""
    try:
        record = json.loads(data)
    except ValueError, RecursionError:
        return None
    if not isinstance(record, dict):
        return None
    for name, body in record.items():
        if not isinstance(body, dict):
            continue
        if name == "STATUS":
            return _status(body)
        if name == "GETID" and valid_id(body.get("id")):
            return UnitId(body["id"])
        if name == "CHKID":
            return IdResult(body.get("result") == "OK")
        if name == "VERS" and isinstance(body.get("major"), str) and isinstance(body.get("minor"), str):
            return Version(body["major"], body["minor"])
        if name == "err":
            return Refused(str(body.get("code", "")))
    return None
