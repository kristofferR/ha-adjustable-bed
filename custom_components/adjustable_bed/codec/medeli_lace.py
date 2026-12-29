"""58 5A framing used by the Medeli and Lace Smart Bed iPhone apps."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from enum import IntEnum
from typing import Final


class Group(IntEnum):
    KEY = 0x0001
    STATUS = 0x0003
    MOTORS = 0x0004
    CLOCK = 0x0009
    WAKE = 0x0020
    SLEEP = 0x0021
    ANTI_SNORE = 0x0022
    SNORE_HISTORY = 0x0023
    VERSION = 0xFAFD


_MAGIC: Final = b"\x58\x5a"
_OVERHEAD: Final = 15
_HEADER_LENGTH: Final = _OVERHEAD - 1
IGNORED: Final = frozenset({0x1008, 0x100B, 0xFAFB, 0xFAFC})
SCHEDULES: Final = frozenset({Group.WAKE, Group.SLEEP, Group.ANTI_SNORE})


def _sum8(frame: bytes | bytearray) -> int:
    return sum(frame) & 0xFF


def frame(group: int, payload: bytes) -> bytes:
    """Encode a command using the common envelope."""
    body = (
        _MAGIC
        + (_OVERHEAD + len(payload)).to_bytes(2, "big")
        + b"\x01\x00\x00\x03"
        + group.to_bytes(2, "big")
        + b"\x00\x01"
        + len(payload).to_bytes(2, "big")
        + payload
    )
    return body + bytes((_sum8(body),))


def key(value: int) -> bytes:
    return frame(Group.KEY, bytes((value,)))


def query(group: Group) -> bytes:
    return frame(group, b"\x01")


def schedule(group: Group, enabled: bool, at: time) -> bytes:
    return frame(group, bytes((int(enabled), at.hour, at.minute)))


def anti_snore(enabled: bool, start: time, end: time, sensitivity: int) -> bytes:
    return frame(
        Group.ANTI_SNORE,
        bytes((int(enabled), start.hour, start.minute, end.hour, end.minute, sensitivity)),
    )


def clock(now: datetime) -> bytes:
    return frame(
        Group.CLOCK,
        now.year.to_bytes(2, "big")
        + bytes((now.month, now.day, now.hour, now.minute, now.second, now.isoweekday())),
    )


@dataclass(frozen=True, slots=True)
class Reply:
    group: int
    payload: bytes


@dataclass(frozen=True, slots=True)
class ReceivedFrame:
    data: bytes
    began_before_submission: bool
    began_after_report_query: bool = False


class _ReplyBuffer:
    def __init__(self) -> None:
        self._pending = bytearray()
        self._before_submission = 0
        self._before_report: int | None = None
        self._tracks_report_queries = False
        self._command_since_query = False

    def mark_submission(self) -> None:
        """Keep partial notifications but distinguish them from command replies."""
        self.mark_prior_bytes()
        self._command_since_query = True

    def mark_prior_bytes(self) -> None:
        """Keep buffered prefixes available only for unsolicited reports."""
        self._before_submission = len(self._pending)

    def reset_report(self) -> None:
        """Clear report ownership while keeping fragments from this connection."""
        self._tracks_report_queries = True
        self._before_report = None

    def mark_report_query(self) -> None:
        """Mark a snore query without disturbing pending command replies."""
        self._tracks_report_queries = True
        self._before_report = len(self._pending)
        self._command_since_query = False

    def clear(self) -> None:
        self._pending.clear()
        self._before_submission = 0
        if self._before_report is not None:
            self._before_report = 0

    def _discard(self, start: int, end: int) -> None:
        self._before_submission -= min(end, self._before_submission) - min(
            start, self._before_submission
        )
        if self._before_report is not None:
            self._before_report -= min(end, self._before_report) - min(start, self._before_report)
        del self._pending[start:end]

    def _take(self, start: int, data: bytes) -> ReceivedFrame:
        frame = ReceivedFrame(
            data,
            start < self._before_submission,
            self._before_report is not None and start >= self._before_report,
        )
        self._discard(start, start + len(data))
        return frame


class MedeliBuffer(_ReplyBuffer):
    """Strip leading noise before extracting a length-delimited frame."""

    def push(self, chunk: bytes) -> list[ReceivedFrame]:
        pending = self._pending
        pending.extend(chunk)
        frames: list[ReceivedFrame] = []
        while len(pending) >= 4:
            start = pending.find(_MAGIC)
            if start < 0:
                self.clear()
                break
            self._discard(0, start)
            if len(pending) < 4:
                break
            size = int.from_bytes(pending[2:4], "big")
            if not 16 <= size <= 256:
                self._discard(0, 2)
                continue
            if self._tracks_report_queries:
                # A key echo can interrupt a report before its group arrives.
                # A second preamble and length cannot be part of this header.
                restart = pending.find(_MAGIC, 3, 11)
                if (
                    restart >= 0
                    and 16 <= int.from_bytes(pending[restart + 2 : restart + 4], "big") <= 256
                ):
                    self._discard(0, restart)
                    continue
                if pending[8:10] == b"\x00\x23":
                    boundary = self._report_end(size)
                    if boundary is None:
                        break
                    if boundary < size or self._before_report != 0:
                        self._discard(0, boundary)
                        continue
            if len(pending) < size:
                break
            frames.append(self._take(0, bytes(pending[:size])))
        if len(pending) > 512:
            self.clear()
        return frames

    def _is_reply_header(self, start: int) -> bool:
        pending = self._pending
        length = int.from_bytes(pending[start + 2 : start + 4], "big")
        payload_length = int.from_bytes(pending[start + 12 : start + 14], "big")
        return (
            16 <= length <= 256
            and pending[start + 4 : start + 8] == b"\x02\x00\x00\x03"
            and pending[start + 10 : start + 12] == b"\x00\x01"
            and payload_length <= length - _OVERHEAD
        )

    def _report_end(self, size: int) -> int | None:
        """Locate the next reply without reading its bytes as snore minutes."""
        pending = self._pending
        live = self._before_report == 0
        # A submission offset of zero can mean a command preceded even
        # the first report byte. Only skip the search if no command ran.
        if live and not self._command_since_query:
            return size
        # More of the report may arrive between a command and its echo.
        # A reply to that command cannot start before submission.
        search_from = max(10, self._before_submission) if live else 10
        intact = len(pending) >= size and _sum8(pending[: size - 1]) == pending[size - 1]
        # An intact report can contain a matching preamble in its bitmap. A
        # header crossing its end, though, can be the start of the next frame.
        if intact:
            search_from = max(search_from, size - _HEADER_LENGTH + 1)

        start = pending.find(_MAGIC, search_from, size + 1)
        while 0 <= start < size and len(pending) >= start + _HEADER_LENGTH:
            if self._is_reply_header(start):
                return start
            start = pending.find(_MAGIC, start + 1, size + 1)
        if live or intact:
            if 0 <= start < size or (len(pending) == size and pending[-1] == _MAGIC[0]):
                return None
            return size
        # A split successor may start as late as the old frame's last byte.
        if len(pending) >= size + _HEADER_LENGTH - 1:
            return size
        return None


class LaceBuffer(_ReplyBuffer):
    """Extract checksum-valid frames from any offset before trimming the remainder."""

    def push(self, chunk: bytes) -> list[ReceivedFrame]:
        pending = self._pending
        pending.extend(chunk)
        # Two consecutive preamble starts cannot belong to the same report.
        # They may arrive together or in separate notifications.
        if self._tracks_report_queries and pending == _MAGIC[:1] * 2:
            self._discard(0, 1)
        if len(pending) > 4096:
            self.clear()
            return []
        frames: list[ReceivedFrame] = []
        while (found := self._next_frame()) is not None:
            start, data = found
            frames.append(self._take(start, data))
        if len(pending) > 1:
            start = pending.find(_MAGIC)
            if start < 0:
                self.clear()
            else:
                self._discard(0, start)
        return frames

    def _next_frame(self) -> tuple[int, bytes] | None:
        pending = self._pending
        for start in range(len(pending) - 3):
            if pending[start : start + 2] != _MAGIC:
                continue
            size = int.from_bytes(pending[start + 2 : start + 4], "big")
            if 16 <= size <= 300 and start + size <= len(pending):
                data = bytes(pending[start : start + size])
                if _sum8(data[:-1]) == data[-1]:
                    return start, data
        return None


def reply(data: bytes) -> Reply | None:
    """Validate direction and bounds before dispatching an assembled reply."""
    if len(data) < 16 or data[4] != 2:
        return None
    group = int.from_bytes(data[8:10], "big")
    size = int.from_bytes(data[12:14], "big")
    if group in IGNORED or size > len(data) - _OVERHEAD:
        return None
    return Reply(group, data[14 : 14 + size])


class PrivateReports:
    """Identify snore data on one unnamed diagnostic stream before dispatch."""

    def __init__(self) -> None:
        self._tail = b""
        self._remaining = 0

    def feed(self, chunk: bytes) -> bool:
        # The group ends at byte ten, before the first minute bitmap. A
        # checksum cannot protect fragments already written to a capture.
        data = self._tail + chunk
        self._tail = data[-9:]
        private = self._remaining > 0
        self._remaining = max(0, self._remaining - len(chunk))
        start = data.find(_MAGIC)
        while 0 <= start <= len(data) - 10:
            size = int.from_bytes(data[start + 2 : start + 4], "big")
            group = int.from_bytes(data[start + 8 : start + 10], "big")
            if 16 <= size <= 300 and data[start + 4] == 2 and group == Group.SNORE_HISTORY:
                private = True
                self._remaining = max(self._remaining, start + size - len(data))
            start = data.find(_MAGIC, start + 1)
        return private


def snore_minutes(payload: bytes) -> tuple[tuple[int, ...], ...]:
    """Minute indices within each hourly record. The first byte is unused."""
    hours = []
    for offset in range(0, min(len(payload), 108), 9):
        bitmap = payload[offset + 1 : offset + 9]
        hours.append(
            tuple(
                minute
                for minute in range(min(60, len(bitmap) * 8))
                if bitmap[minute // 8] & (1 << (minute % 8))
            )
        )
    return tuple(hours)
