"""Jinyatu's CRLF-terminated FA command and FB query records."""

from typing import Final

HEADER: Final = b"\xee\xbf"
END: Final = b"\r\n"


def frame(group: int, field: int, code: int, value: int, last: int = 0) -> bytes:
    body = HEADER + bytes(number & 0xFF for number in (group, field, code, value, last))
    return body + sum(body).to_bytes(2, "big") + END


def command(code: int, value: int = 0) -> bytes:
    return frame(0xFA, 0, code, value)


def query(field: int) -> bytes:
    return frame(0xFB, field, 0, 0)


class Replies:
    """Collect CRLF-terminated records without treating them as position data."""

    def __init__(self) -> None:
        self._pending = bytearray()

    def feed(self, data: bytes) -> tuple[bytes, ...]:
        self._pending.extend(data)
        replies = []
        while (end := self._pending.find(END)) >= 0:
            frame = bytes(self._pending[max(0, end - 9):end + 2])
            del self._pending[:end + 2]
            if (
                len(frame) == 11 and frame.startswith(HEADER)
                and int.from_bytes(frame[7:9], "big") == sum(frame[:7])
            ):
                replies.append(frame[2:7])
        if len(self._pending) > 10:
            del self._pending[:-10]
        return tuple(replies)
