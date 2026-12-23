"""Mok Planet bed frames, big-endian.

``01 01``, a four-byte channel of zeros, the frame type, frame count 1, frame index
0, a sequence number, a message number and its content, then CRC-32 over all of
that and a fixed ending. The bed answers with the same sequence and message number.
Frames go out in 20-byte pieces. The ending is the only way to find where one stops.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Final

_BASE: Final = "0000{}-0000-1000-8000-00805f9b34fb"
WRITE_SERVICE: Final = _BASE.format("ffe5")
WRITE: Final = _BASE.format("ffe9")
NOTIFY_SERVICE: Final = _BASE.format("ffe0")
NOTIFY: Final = _BASE.format("ffe4")

END: Final = b"$_@-"
_HEAD: Final = struct.Struct(">BBiBHHHH")
_SHORTEST: Final = 21  # A shorter record holds no message number.
_ACK, _POST, _REQUEST, _REPLY = range(4)
PIECE: Final = 20
PIECE_GAP_MS: Final = 30
SEQUENCES: Final = 127

_CONTROL: Final = 0x2500
_ANTI_SNORE_DEMO: Final = 0x25F1

BACK: Final = 0
LEGS: Final = 1
EVERYTHING: Final = -1


@dataclass(frozen=True, slots=True)
class Request:
    """A message to the bed. Its frame differs with every sequence number."""

    message: int
    content: bytes

    def frame(self, sequence: int) -> bytes:
        head = _HEAD.pack(1, 1, 0, _REQUEST, 1, 0, sequence, self.message) + self.content
        return head + zlib.crc32(head).to_bytes(4) + END


def _control(key: int, value: int = 0, place: int = 0) -> Request:
    return Request(_CONTROL, struct.pack(">bbb", key, value, place))


def movement(place: int, *, up: bool) -> Request:
    """Start one section. Only STOP ends it early."""
    return _control(2 if up else 1, 1, place)


def stop(place: int) -> Request:
    return _control(0, 0, place)


def mode(key: int) -> Request:
    """Start a mode, which the bed runs by itself."""
    return _control(key)


def anti_snore_demo(on: bool) -> Request:
    return Request(_ANTI_SNORE_DEMO, bytes((on,)))


def pieces(frame: bytes) -> list[bytes]:
    return [frame[start : start + PIECE] for start in range(0, len(frame), PIECE)]


def reply_wait_ms(frame: bytes) -> int:
    """How long the app holds the next frame back for a reply. It looks every 5 ms."""
    return -(-(2 * len(frame) + 500) // 5) * 5


@dataclass(frozen=True, slots=True)
class Reply:
    sequence: int
    message: int
    status: int | None  # 0 is success.


class Receiver:
    """Joins notifications into frames and keeps the replies.

    The bed can also send its state unasked. The app shows none of it.
    """

    def __init__(self) -> None:
        self._buffer = b""

    def feed(self, data: bytes) -> list[Reply]:
        *records, rest = (self._buffer + data).split(END)
        self._buffer = rest[-1024:]
        return [reply for record in records if (reply := _reply(record)) is not None]


def _reply(record: bytes) -> Reply | None:
    head, checksum = record[:-4], record[-4:]
    if len(record) + len(END) < _SHORTEST or zlib.crc32(head).to_bytes(4) != checksum:
        return None
    *_, kind, _count, _index, sequence, message = _HEAD.unpack_from(head)
    if kind not in (_ACK, _REPLY):
        return None
    content = head[_HEAD.size :]
    return Reply(sequence, message, int.from_bytes(content[:2]) if len(content) >= 2 else None)
