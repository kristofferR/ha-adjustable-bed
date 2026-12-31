"""Smart Mattress Pro text commands, binary air cells and JSON notifications."""

from __future__ import annotations

import json
import struct
from collections.abc import Iterable, Iterator
from typing import Final

SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fff2-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
# Wire order is the first cell of each row, the second of each, then the single cell.
CELL_ORDER: Final = (*range(1, 33, 2), *range(2, 33, 2), 33)
_STRENGTH: Final = {"raise": (1, (10, 30, 100)), "lower": (2, (3, 5, 10))}
_MAX_BUFFER: Final = 16384
_INVALID_NUMBER: Final = b"Invalid Number ! ==> The number should be either 1, 2, 3 or 4\r"


def text(code: str, value: int | None = None) -> bytes:
    suffix = "" if value is None else f"{value}&"
    return f"#{code}&{suffix}\r\n".encode("ascii")


def adjust(cells: Iterable[int], direction: str, level: int) -> bytes:
    selected = set(cells)
    if not selected or any(type(c) is not int or c not in CELL_ORDER for c in selected):
        raise ValueError("Choose cells 1 to 33")
    if direction not in _STRENGTH or type(level) is not int or level not in range(3):
        raise ValueError("Invalid cell adjustment")
    side, strengths = _STRENGTH[direction]
    mask = bytearray(5)
    for i, cell in enumerate(CELL_ORDER):
        if cell in selected:
            mask[i // 7] |= 64 >> (i % 7)
    return b"#B1&" + mask + bytes((side, strengths[level], 30)) + b"\r\n"


def pressures(values: object, previous: list[float | None]) -> list[float | None] | None:
    if not isinstance(values, list) or len(values) < len(CELL_ORDER):
        return None
    result = previous.copy()
    for cell, value in zip(CELL_ORDER, values, strict=False):
        if type(value) in (int, float) and 0 < value <= 3000:
            result[cell - 1] = value / 10
    return result


def points(rows: list[object]) -> list[int]:
    return [
        cell
        for row in rows
        if type(row) is int and 1 <= row <= 16
        for cell in (row * 2 - 1, row * 2)
    ]


def _records(data: bytes) -> list[dict[str, object]]:
    """A complete unsolicited M block contains four fixed-size pressure records."""
    if not data.startswith(b"M") or len(data) != 1648:
        return []
    result = []
    for packet in struct.iter_unpack(">6B168H33H2B", data[8:]):
        y, m, d, hour, minute, second = packet[:6]
        result.append(
            {
                "time": f"20{y:02}-{m:02}-{d:02} {hour:02}:{minute:02}:{second:02}",
                "surface": packet[6:174],
                "air": packet[174:207],
                "position": packet[207],
                "pose": packet[208],
            }
        )
    return result


class Stream:
    """Keep incomplete lines and diagnostic blocks on this subscription only."""

    def __init__(self) -> None:
        self._tail = b""
        # An empty buffer means LOGSTART arrived in its own notification.
        self._log: bytearray | None = None

    def feed(self, chunk: bytes) -> Iterator[tuple[str | None, object]]:
        if self._log is None and (chunk in (b"C", b"\x18") or _INVALID_NUMBER in chunk):
            return
        if b"LOGSTART" in chunk:
            chunk, _, start = chunk.partition(b"LOGSTART")
            if not chunk or self._log is None:
                self._log = bytearray()
            self._log.extend(start)
        elif b"LOGEND" in chunk:
            end, _, chunk = chunk.partition(b"LOGEND")
            records = _records(bytes(self._log or b"") + end)
            self._log = None
            if records:
                yield None, records
        elif self._log is not None:
            self._log.extend(chunk)
            chunk = b""
        if self._log is not None and len(self._log) > _MAX_BUFFER:
            self._log = None
        if not chunk:
            return
        self._tail += chunk
        if len(self._tail) > _MAX_BUFFER:
            self._tail = b""
            return
        # A delimiter split across callbacks waits for the next intact one.
        if b"\r\n" not in chunk:
            return
        parts = self._tail.split(b"\r\n")
        self._tail = b""
        for i, line in enumerate(parts):
            try:
                msg = json.loads(line.decode("utf-8"))
            except ValueError, RecursionError:
                if i == len(parts) - 1:
                    self._tail = line
                continue
            if isinstance(msg, dict) and isinstance(code := msg.get("code"), str) and "data" in msg:
                yield code, msg["data"]
