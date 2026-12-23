"""Sofasis Bluetooth relay kit: compact JSON over one service.

Every command is one JSON object with a running ``id``, written whole. The main
unit moves its own motor and relays commands to additional units, which are
addressed by the MAC address it reports for them. A start frame is sent once and
the motor runs until STOP, its own limit or the frame's ``dur``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final, Literal

from .json_record import compact_json

SERVICE: Final = "a5f10000-9b2c-4d6e-8f01-2c7a9e5b1d00"
COMMAND: Final = "a5f10001-9b2c-4d6e-8f01-2c7a9e5b1d00"
UNITS: Final = "a5f10002-9b2c-4d6e-8f01-2c7a9e5b1d00"
STATUS: Final = "a5f10003-9b2c-4d6e-8f01-2c7a9e5b1d00"
INFO: Final = "a5f10004-9b2c-4d6e-8f01-2c7a9e5b1d00"
# They carry the MAC address of every unit, so support captures hide them.
PRIVATE: Final = frozenset({COMMAND, UNITS, STATUS, INFO})

type Direction = Literal["FWD", "REV"]
type Action = Literal["FWD", "REV", "STOP"]

_DIRECTIONS: Final[dict[object, Direction]] = {"FWD": "FWD", "REV": "REV"}
_LIST_LIMIT: Final = 16384


def movement(number: int, action: Action, mac: str | None = None, duration_ms: int | None = None) -> bytes:
    """Start or stop one motor: the main unit's own, or the unit at ``mac``."""
    record: dict[str, object] = {
        "id": number, "t": "MASTER" if mac is None else "NODE", "ch": "MOTOR1", "act": action,
    }
    if mac is not None:
        record["mac"] = mac
    if duration_ms is not None:
        record["dur"] = duration_ms
    return compact_json(record)


def list_units(number: int) -> bytes:
    """Ask the main unit for itself and its additional units."""
    return compact_json({"id": number, "op": "GET_LIST"})


@dataclass(frozen=True, slots=True)
class Unit:
    """One row of the unit list."""

    mac: str
    main: bool
    online: bool
    # The direction its motor runs in, or None while it rests.
    moving: Direction | None
    # It measures motor current, and so notices the end of travel.
    senses_current: bool
    # The end it rests at. Older firmware never reports one.
    end: Direction | None


@dataclass(frozen=True, slots=True)
class Status:
    """One status notification. A missing or mistyped field is None."""

    event: str
    mac: str
    status: str | None
    # IDLE, FWD or REV.
    relay: str | None
    online: bool | None
    busy: str | None
    reason: str | None
    end: Direction | None
    run_ms: int | None


@dataclass(frozen=True, slots=True)
class Info:
    """The main unit's own record."""

    firmware: str | None
    mac: str | None


def _mac(value: object) -> str:
    return value.strip().upper() if isinstance(value, str) else ""


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _json(text: str) -> object:
    try:
        return json.loads(text)
    except RecursionError as err:
        raise ValueError("JSON is nested too deeply") from err


def _unfinished(text: str) -> bool:
    """Whether ``text`` stops inside a JSON object, so more of it may follow."""
    if not text.lstrip().startswith("{"):
        return False
    expected, quoted, escaped = "", False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "{[":
            expected += "}" if char == "{" else "]"
        elif char in "}]":
            if expected[-1:] != char:
                return False
            expected = expected[:-1]
    return quoted or bool(expected)


class UnitList:
    """Joins list notifications until one JSON object is complete."""

    def __init__(self) -> None:
        self._data = b""

    def reset(self) -> None:
        self._data = b""

    def feed(self, data: bytes) -> tuple[Unit, ...] | None:
        """Return the units of a complete list. A repeated or missing MAC address drops the row."""
        self._data += data
        text = self._data.decode("utf-8", "replace")
        try:
            document = _json(text)
        except ValueError:
            if len(text) > _LIST_LIMIT or not _unfinished(text):
                self.reset()
            return None
        self.reset()
        rows = document.get("devices") if isinstance(document, dict) else None
        if not isinstance(rows, list):
            return None
        units: dict[str, Unit] = {}
        for row in rows:
            if not isinstance(row, dict) or not (mac := _mac(row.get("mac"))):
                continue
            units.setdefault(mac, Unit(
                mac, row.get("role") == "MASTER", row.get("online") is True,
                _DIRECTIONS.get(_text(row.get("relay"))), row.get("cs") is True,
                _DIRECTIONS.get(_text(row.get("end"))),
            ))
        return tuple(units.values())


def parse_status(data: bytes) -> Status | None:
    """Read one status notification, which always carries a whole JSON object."""
    try:
        record = _json(data.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    relay, run, online = _text(record.get("relay")), record.get("run"), record.get("online")
    return Status(
        _text(record.get("ev")) or "", _mac(record.get("mac")), _text(record.get("status")),
        relay if relay in ("IDLE", "FWD", "REV") else None,
        online if isinstance(online, bool) else None,
        _text(record.get("busy")), _text(record.get("reason")),
        _DIRECTIONS.get(_text(record.get("end"))), run if type(run) is int else None,
    )


def parse_info(data: bytes) -> Info:
    """Read the information record. Anything unreadable is left out."""
    try:
        record = _json(data.decode("utf-8", "replace"))
    except ValueError:
        record = None
    if not isinstance(record, dict):
        return Info(None, None)
    firmware, build = _text(record.get("fw")) or None, record.get("build")
    if firmware is not None and isinstance(build, int | str):
        firmware = f"{firmware} (build {build})"
    return Info(firmware, _mac(record.get("mac")) or None)
