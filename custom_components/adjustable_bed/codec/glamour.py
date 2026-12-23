"""Glamour air mattress frames, on HEKA's nine-byte envelope.

Version and sensor requests stop after five bytes plus the sum. The clock's
weekday counts in the sum, but the sum then replaces it, so it is never sent.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Final

from .heka import frame

MODE_READ: Final = b"\x8e\x5a\x30"
MODE: Final = b"\x8e\x5a\x31"
SIDED_VERSION: Final = b"\x8e\x5a\x32"
CLOCK_REQUEST: Final = b"\x8e\x5a\x35"
CLOCK: Final = b"\x8e\x5a\x36"
SEQUENCE: Final = b"\x8e\x5a\x38"
TIMES: Final = b"\x8e\x5a\x39"
PRESSURES: Final = b"\x8e\x5a\x3a"
MODE_PUSH: Final = b"\x8e\x5a\x3d"
RANGE_SET: Final = b"\x8e\x5a\x41"
RANGE: Final = b"\x8e\x5a\x42"
SPEED_SET: Final = b"\x8e\x5a\x43"
SPEED: Final = b"\x8e\x5a\x44"
ACTIVATION: Final = b"\x8e\x5a\x45"
FEEL: Final = b"\x8e\x5a\x48"
CHECK: Final = b"\x8e\x5a\x60"
OCCUPANCY: Final = b"\x8e\x5a\x61"
TEMPERATURE: Final = b"\x8e\x5a\x62"
SIDE_LINK: Final = b"\x8e\x5a\x63"
AIRFLOW: Final = b"\x8e\x5a\x64"
AIRFLOW_RESULT: Final = b"\x8e\x5a\x65"
NOISE: Final = b"\x8e\x5a\x66"
NOISE_RESULT: Final = b"\x8e\x5a\x67"
PUMPS: Final = b"\x8e\x5a\x68"
PUMPS_RESULT: Final = b"\x8e\x5a\x69"
SENSOR_HISTORY: Final = b"\x8e\x5a\x6a"
AIRFLOW_HISTORY: Final = b"\x8e\x5a\x6b"
LOCK_HISTORY: Final = b"\x8e\x5a\x6c"
VERSION: Final = b"\xa5\xa5\x0d"
SENSORS: Final = b"\x0e\x20\x01"

# Zone pressures under the sleeper, and body movement.
BODY_REPORTS: Final = frozenset({PRESSURES, b"\x8e\x5a\x3c"})
# Pushes the app answers with their own head and 1.
ANSWERED: Final = frozenset({SEQUENCE, TIMES, PRESSURES, MODE_PUSH})
CHECK_RESULTS: Final = frozenset({AIRFLOW_RESULT, NOISE_RESULT, PUMPS_RESULT})


def control(head: bytes, *fields: int) -> bytes:
    return frame(head, *fields)


def short(head: bytes, *fields: int) -> bytes:
    body = (head + bytes(fields)).ljust(5, b"\0")
    return body + sum(body).to_bytes(2, "big")


def clock(head: bytes, now: datetime) -> bytes:
    """Local time under the clock head, or under the request head as an answer."""
    body = head + bytes((now.year - 2000, now.month, now.day, now.hour, now.minute, now.second))
    return body + (sum(body) + now.weekday()).to_bytes(2, "big")


def bits(value: int) -> list[int]:
    """Set bit numbers of a fault or pump byte, lowest first."""
    return [bit for bit in range(8) if value >> bit & 1]


def two_bytes(payload: Sequence[int]) -> int:
    """The app multiplies the high byte by 255, not 256. The unit is not stated."""
    return payload[0] * 255 + payload[1]
