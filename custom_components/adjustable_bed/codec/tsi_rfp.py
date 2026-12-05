"""Wire records for TSI RFP 1.0.3 (16)."""

from __future__ import annotations

from dataclasses import dataclass
from struct import Struct
from typing import Final

from .okin_nframe import parameter_record

STATUS: Final = bytes(4)
LIGHT_TOGGLE: Final = bytes.fromhex("00 02 00 00")
MOTION: Final = {
    "head_up": b"\0\0\0\x01",
    "head_down": b"\0\0\0\x02",
    "foot_up": b"\0\0\0\x04",
    "foot_down": b"\0\0\0\x08",
    "lumbar_up": b"\0\0\0\x10",
    "lumbar_down": b"\0\0\0\x20",
}
MEMORY: Final = {
    2: bytes.fromhex("00 00 20 00"),
    3: bytes.fromhex("00 00 40 00"),
    4: bytes.fromhex("00 00 80 00"),
    5: bytes.fromhex("00 01 00 00"),
    6: bytes.fromhex("40 00 00 00"),
    7: bytes.fromhex("80 00 00 00"),
    8: bytes.fromhex("10 00 00 00"),
}
FLAT: Final = bytes.fromhex("08 00 00 00")
ZERO_G: Final = bytes.fromhex("00 00 10 00")
HEAD_MASSAGE: Final = bytes.fromhex("00 00 08 00")
FOOT_MASSAGE: Final = bytes.fromhex("00 00 04 00")
WEAKEN_HEAD_MASSAGE: Final = bytes.fromhex("00 80 00 00")
MASSAGE_MODE: Final = bytes.fromhex("04 00 00 00")
ROUTINES: Final = {
    "sleep_aid": bytes.fromhex("00 00 01 00"),
    "yoga": bytes.fromhex("00 40 00 00"),
}
INTERRUPT: Final = bytes.fromhex("02 00 00 03")
_MOTOR_COUNTERS: Final = Struct("<3h")


@dataclass(frozen=True, slots=True)
class Status:
    """App-observed fields from the zero-key response."""

    light: bool
    routine_gate: bool
    music_massage: bool
    mode_or_best_frequency: int
    best_plus_frequency: int
    counter_magnitudes: tuple[int, int, int]


def next_csn(previous: int) -> int:
    """Advance the unsigned sequence byte, skipping zero on the wire."""
    return previous % 255 + 1


def frame(csn: int, side: int, key: bytes, parameter: int | None = None) -> bytes:
    """Encode a stamped TSI command, with the optional low parameter byte."""
    if len(key) != 4:
        raise ValueError("TSI RFP command keys contain four bytes")
    tail = () if parameter is None else (parameter & 0xFF,)
    return parameter_record(csn, (0x04, side, *key, *tail), size=8 + len(tail))


def decode_status(data: bytes | bytearray) -> Status | None:
    """Decode one zero-key notification without assuming counter or frequency units."""
    # The first byte is a tag in the app, independent of the buffer length.
    if len(data) < 26 or data[0] not in (0x20, 0x24, 0x28) or data[4:8] != STATUS:
        return None
    flags = data[12]
    head, foot, lumbar = _MOTOR_COUNTERS.unpack_from(data, 20)
    return Status(
        light=bool(flags & 0x01),
        routine_gate=bool(flags & 0x04),
        music_massage=bool(flags & 0x40),
        mode_or_best_frequency=data[13],
        best_plus_frequency=data[-3],
        counter_magnitudes=(abs(head), abs(foot), abs(lumbar)),
    )
