"""HEKA bound mattress clock, report storage and live data."""

from calendar import monthrange
from datetime import datetime
from functools import reduce
from operator import xor
from typing import Final, NamedTuple

READ_CLOCK: Final = 1
SET_CLOCK: Final = 2
BOUNDS: Final = 3
PAGE: Final = 4
ERASE: Final = 5
STREAM: Final = 6
PREFIX: Final = b"\xea\xea"


def frame(op: int, *fields: int) -> bytes:
    body = PREFIX + bytes((op, *fields))
    return body + bytes((reduce(xor, body),))


def clock(when: datetime) -> bytes:
    return frame(
        SET_CLOCK, when.year - 2000, when.month, when.day, when.hour, when.minute, when.second
    )


def page(address: int) -> bytes:
    return frame(PAGE, *address.to_bytes(2, "little"))


def valid(data: bytes, size: int) -> bool:
    return len(data) >= size and not reduce(xor, data)


def clock_time(data: bytes) -> datetime | None:
    if not data.startswith(PREFIX + b"\x01") or not valid(data, 10):
        return None
    try:
        return datetime(data[3] + 2000, data[4], data[5], data[6], data[7], data[8])
    except ValueError:
        return None


def switched(data: bytes, enabled: bool) -> bool:
    return data in (frame(STREAM, enabled), b"\xee\xee" + frame(STREAM, enabled)[2:])


class Sample(NamedTuple):
    rtc: int
    result: int
    adjustment: int


def sample(data: bytes) -> Sample | None:
    if len(data) == 10:
        if not data.startswith(b"\xea\xea\x06\x02"):
            return None
    elif (
        len(data) != 11
        or not valid(data, 11)
        or not data.startswith((b"\xea\xea\x06\x02", b"\xee\xee\x03\x02"))
    ):
        return None
    if data[8] > 16:
        return None
    return Sample(int.from_bytes(data[4:8], "little"), data[8], data[9])


LISTEN: Final = frame(STREAM, 2)


def segments(data: bytes) -> tuple[range, ...]:
    if not data.startswith(PREFIX + b"\x03") or not valid(data, 12):
        raise ValueError("Invalid report bounds")
    start, end, low, high = (int.from_bytes(data[i : i + 2], "little") for i in (3, 5, 7, 9))
    if start == end:
        return ()
    if not (low <= start < high and low <= end <= high):
        raise ValueError("Report outside storage")
    return (
        (range(start, end, 16),) if start < end else (range(start, high, 16), range(low, end, 16))
    )


class Record(NamedTuple):
    year: int
    month: int
    day: int
    hour: int
    minute: int
    status: int
    start: bool


class Records:
    """Only the preceding date crosses page boundaries within one segment."""

    def __init__(self) -> None:
        self.date: tuple[int, int, int] | None = None

    def decode(self, data: bytes) -> list[Record]:
        result: list[Record] = []
        while len(data) >= 2 and not data.startswith(b"\xff\xff"):
            size = 2 if data[0] & 128 else 4
            if len(data) < size:
                break
            v, data = int.from_bytes(data[:size], "big"), data[size:]
            if size == 4:
                year = 2026 + (v >> 27 & 15)
                month, day = v >> 23 & 15, v >> 18 & 31
                valid = 1 <= month <= 12 and 1 <= day <= monthrange(year, month)[1]
                self.date = (year, month, day) if valid else None
                v >>= 3
            hour, minute = v >> 10 & 31, v >> 4 & 63
            if self.date and hour < 24 and minute < 60:
                result.append(Record(*self.date, hour, minute, v & 7, bool(v & 8)))
        return result
