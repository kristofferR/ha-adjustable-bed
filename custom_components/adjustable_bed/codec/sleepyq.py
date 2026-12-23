"""SleepyQ (星港智能) encrypted commands and reports.

The envelope is Stareep MI's AA 10 carrier under this app's own key, always with
the full ciphertext and checksum. The app's plain route is ``codec/shus.py``.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import IntEnum
from typing import Final

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .stareep_mi import Elements, seal, unseal

SERVICE_UUID: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
WRITE_UUID: Final = "0000ffe2-0000-1000-8000-00805f9b34fb"

_HEADER: Final = b"\xaa\x10"
_CIPHER: Final = Cipher(algorithms.AES(b"yzm_blue_2020_01"), modes.ECB())
FIRST_WRITE: Final = 20

type Alarm = tuple[int, int, int, int]
type Snore = tuple[int, int, int]


class Record(IntEnum):
    """The record types whose values this integration reads."""

    RATES = 0x05
    ACK = 0x0F
    MAINBOARD = 0x14
    BLUETOOTH = 0x15
    LIFT = 0x18
    MODE = 0x19
    TOP_UP = 0x1A
    WAKE = 0x1C
    SNORE = 0x1E
    VITALS_WIDE = 0x20
    VITALS = 0x2B
    ZONES = 0x48
    PRESSURES = 0x49
    VITALS_2 = 0x4D
    PUMP = 0x5C
    EXPERIENCE = 0x5E
    AUTOMATIC = 0x61


def _frame(*elements: bytes) -> bytes:
    body = b"".join(bytes((len(element) + 1,)) + element for element in elements)
    return _seal(bytes((len(body) + 1,)) + body)


def _seal(plain: bytes) -> bytes:
    return seal(plain, preserve_ciphertext=True, cipher=_CIPHER)


def _words(values: Sequence[int]) -> bytes:
    return b"".join(value.to_bytes(2, "big") for value in values)


AUTOMATIC_QUERY: Final = _frame(b"\x4c")
VERSION_QUERY: Final = _frame(b"\x13" + bytes(6))


def account(number: str) -> bytes:
    """The app's five account bytes. Any other size does not fit its clock frame."""
    value = int(number) if number.isascii() and number.isdecimal() else 0
    if not 1 << 32 <= value < 1 << 40:
        raise ValueError("The account must fill five bytes")
    return value.to_bytes(5, "big")


def clock(epoch: int, account_bytes: bytes) -> bytes:
    return _frame(b"\x12" + epoch.to_bytes(4, "big"), b"\x13\xf1" + account_bytes)


def lift(left_head: int, left_foot: int, right_head: int, right_foot: int) -> bytes:
    """An absolute target in 5% steps, 0 to 20. The protocol has no stop."""
    return _frame(bytes((0x18, left_head, left_foot, right_head, right_foot, 0x14, 0x12)))


def mode(value: int) -> bytes:
    return _frame(bytes((0x19, value)))


def zones(values: Sequence[int], *, recall: bool = False, short: bool = False) -> bytes:
    """Eight zones, left side first. Zero leaves a zone alone.

    Names without the app's own prefix get no final byte, under the same lengths.
    """
    if len(values) != 8:
        raise ValueError("Expected eight zones")
    return _seal(b"\x14\x13\x48" + _words(values) + (b"" if short else bytes((recall,))))


def automatic(
    side: int, mode: int, *, age: int, height: int, weight: int, sex: int, levels: Sequence[int]
) -> bytes:
    """Side 0 is left. ``levels`` are shoulder, waist, hip and leg."""
    person = bytes((age, height, weight, sex, mode, 0, 0, 0, 0))
    return _frame(bytes((0x4A + side,)) + person + bytes(levels) * 4)


def automatic_off(side: int) -> bytes:
    marks = b"\x00\x00" if side else b"\xff\xff"
    return _frame(bytes((0x4A + side, 0, 0, 0, 0, 1)) + marks + bytes(18))


def automatic_reset(side: int) -> bytes:
    return _frame(b"\x60\x00\x01" if side else b"\x60\x01\x00")


def experience(on: bool) -> bytes:
    return _frame(bytes((0x5E, on)))


def automatic_hours(side: int, start: tuple[int, int], end: tuple[int, int]) -> bytes:
    hours, other = bytes((*start, *end)), b"\xff" * 4
    return _frame(b"\x58" + (other + hours if side else hours + other))


def top_up(hour: int, minute: int, days: int) -> bytes:
    return _frame(bytes((0x1A, hour, minute, days)))


def snore(left: Snore, right: Snore) -> bytes:
    """Per side: lift strength, sensitivity and duration in seconds."""
    return _frame(
        b"\x1e"
        + b"".join(
            bytes((strength, sensitivity)) + seconds.to_bytes(2, "big")
            for strength, sensitivity, seconds in (left, right)
        )
    )


def wake(left: Sequence[Alarm], right: Sequence[Alarm]) -> bytes:
    """The complete alarm table: hour, minute, day bits and lift strength each."""

    def side(alarms: Sequence[Alarm]) -> bytes:
        if len(alarms) > 5:
            raise ValueError("Each side has five alarms")
        rows = b"".join(bytes(alarm) for alarm in alarms)
        return bytes((len(alarms),)) + rows.ljust(20, b"\xff")

    return _frame(b"\x1c" + side(left) + side(right))


def words(data: bytes) -> tuple[int, ...]:
    return tuple(int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data) - 1, 2))


class Stream:
    """Join notifications into frames.

    A notification that starts with the header starts a new frame, as in the
    app. A complete frame is read at once: the app waits for the next one, so it
    sees each answer late. Neither checks the checksum.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> Elements:
        if chunk.startswith(_HEADER):
            self._buffer.clear()
        elif not self._buffer:
            return ()
        self._buffer.extend(chunk)
        records: list[tuple[int, bytes]] = []
        while len(self._buffer) >= 3:
            size = self._buffer[2]
            if not self._buffer.startswith(_HEADER) or size < 21:
                self._buffer.clear()
            elif len(self._buffer) < size:
                break
            else:
                records.extend(unseal(bytes(self._buffer[:size]), _CIPHER))
                del self._buffer[:size]
        return tuple(records)
