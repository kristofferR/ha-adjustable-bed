"""FitBed mattress frames: seven bytes and their sum, low byte first.

The mattress accepts frames whose sum the app never fills in. Self-check,
record, answer and deep-setup frames end in two zero bytes, the version request
carries a literal that does not match its bytes, and an uploaded pressure row
keeps only the low sum byte.
"""

from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Final, NamedTuple

HEAD: Final = b"\x1e\x10"
CONTROL: Final = b"\x1e\x30"
PROGRESS: Final = b"\x1e\x31"
STORE: Final = b"\x0e\x30"

MODE_STATE: Final = HEAD + b"\x01"
BODY: Final = HEAD + b"\x02"
BEDDING: Final = HEAD + b"\x03"
CLOTHING: Final = HEAD + b"\x04"
PRESSURE: Final = HEAD + b"\x06"
ADDRESSES: Final = HEAD + b"\x07"
LEVEL_PAIR: Final = HEAD + b"\x08"
MAP: Final = HEAD + b"\x09"
SENSOR_CHECK: Final = HEAD + b"\x10"
TEMPERATURE: Final = HEAD + b"\x13"
EMPTY_CHECK: Final = HEAD + b"\x14"
EMPTY_RESULT: Final = HEAD + b"\x15"
LOAD_CHECK: Final = HEAD + b"\x16"
LOAD_RESULT: Final = HEAD + b"\x17"
MOVEMENT: Final = HEAD + b"\x21"
DEEP: Final = HEAD + b"\x22"
SPEED_SET: Final = HEAD + b"\x23"
SPEED: Final = HEAD + b"\x24"
FIRMWARE: Final = HEAD + b"\x43"

ADAPTIVE: Final = CONTROL + b"\x01"
MANUAL: Final = CONTROL + b"\x02"
CUSTOM: Final = CONTROL + b"\x03"
FLAT: Final = CONTROL + b"\x04"
FLAT_ALTERNATE: Final = CONTROL + b"\xff"
POWER: Final = CONTROL + b"\x00"
ADAPTIVE_PROGRESS: Final = PROGRESS + b"\x01"
ZONES: Final = PROGRESS + b"\x02"
CUSTOM_PROGRESS: Final = PROGRESS + b"\x03"
FLAT_PROGRESS: Final = PROGRESS + b"\x04"

COUNTS: Final = STORE + b"\xb0"
OCCUPANCY_RECORDS: Final = STORE + b"\xb1"
MOVEMENT_RECORDS: Final = STORE + b"\xb2"
PRESSURE_RECORDS: Final = STORE + b"\xb3"
END_RECORDS: Final = STORE + b"\xba"
CLOCK: Final = STORE + b"\xbb"
ERASE_RECORDS: Final = STORE + b"\xbc"
CLOCK_READ: Final = STORE + b"\xbd"
SENSORS: Final = b"\x0e\x20\x01"

VERSION_REQUEST: Final = bytes.fromhex("1e104348000000a900")
_PRIVATE: Final = (
    BODY, BEDDING, CLOTHING, PRESSURE, ADDRESSES, LEVEL_PAIR, MAP,
    LOAD_CHECK, MOVEMENT, HEAD + b"\x0b", OCCUPANCY_RECORDS, MOVEMENT_RECORDS, PRESSURE_RECORDS,
)


def _sum(values: Sequence[int]) -> bytes:
    return (sum(values) & 0xFFFF).to_bytes(2, "little")


def sealed(head: bytes, *fields: int) -> bytes:
    body = (head + bytes(fields)).ljust(7, b"\0")
    return body + _sum(body)


def bare(head: bytes, *fields: int) -> bytes:
    """A frame whose two sum bytes the app leaves at zero."""
    return (head + bytes(fields)).ljust(9, b"\0")


def sided(head: bytes, side: int, first: int = 0, second: int = 0) -> bytes:
    return sealed(head, first, second, 0, side)


def answer(head: bytes, side: int) -> bytes:
    return sided(head, side, 1)


def bedding(pillow: int, feel: int, conditions: int, preference: int) -> bytes:
    """Conditions and preference enter the sum as signed bytes."""
    body = BEDDING + bytes((pillow, feel, conditions, preference))
    signed = [value - 256 if value > 127 else value for value in (conditions, preference)]
    return body + _sum([*body[:5], *signed])


def clock(now: datetime) -> bytes:
    return (
        CLOCK
        + bytes((now.year - 2000, now.month, now.day, now.hour, now.minute, now.second))
        + b"\0\0"
    )


def record_request(head: bytes, index: int) -> bytes:
    return bare(head, index >> 8, index & 255)


def level_pair(posture: int, high: int, low: int) -> bytes:
    body = LEVEL_PAIR + bytes((posture, high, low))
    return body + _sum(body)


def pressure_rows(posture: int, values: Sequence[int]) -> Iterator[bytes]:
    """Thirty values in four rows of seven and one of two."""
    data = b"".join(value.to_bytes(2, "big") for value in values)
    for row in range(5):
        body = MAP + bytes((posture << 4 | row + 1,)) + data[row * 14 : row * 14 + 14]
        yield body + bytes((sum(body) & 255, 0))


def pressure_row(data: bytes) -> tuple[int, bytes] | None:
    """Return a captured row's number (1 to 5) and its value bytes."""
    if len(data) < 6 or data[3] >> 4 != 1 or not 1 <= data[3] & 15 <= 5:
        return None
    return data[3] & 15, data[4:-2]


class Counts(NamedTuple):
    occupancy: int
    movement: int
    pressure: int


def counts(data: bytes) -> Counts:
    return Counts(*(int.from_bytes(data[i : i + 2], "big") for i in (3, 5, 7)))


def packed_time(data: bytes) -> datetime | None:
    """Year from 2000 in 12 bits, then month 4, day 5, hour 5 and minute 6."""
    value = int.from_bytes(data[:4], "big")
    try:
        return datetime(
            (value >> 20) + 2000, value >> 16 & 15, value >> 11 & 31, value >> 6 & 31, value & 63
        )
    except ValueError:
        return None


class Event(NamedTuple):
    time: datetime
    mode: int
    value: int


def events(data: bytes) -> list[Event]:
    return [
        Event(time, data[i + 4] >> 6, data[i + 4] & 63)
        for i in range(5, len(data) - 4, 5)
        if (time := packed_time(data[i : i + 4])) is not None
    ]


class PressureRecord(NamedTuple):
    time: datetime
    pressures: tuple[int, ...]


def pressure_record(data: bytes) -> PressureRecord | None:
    if len(data) < 18 or (time := packed_time(data[4:8])) is None:
        return None
    return PressureRecord(
        time, tuple(int.from_bytes(data[i : i + 2], "big") for i in range(8, 18, 2))
    )


def private(data: bytes) -> bool:
    """Body details and load, pressure maps, sleep records and both halves' addresses."""
    return data.startswith(_PRIVATE)
