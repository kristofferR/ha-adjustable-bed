"""Okin seating UART frames, notifications and typed legacy words."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntEnum
from typing import Final

from . import keeson


class Group(IntEnum):
    INFO = 1
    MOTION = 2
    HEAT = 0x0A
    AIR = 0x0B
    SONIC = 0x0C
    COOL = 0x0D


def frame(address: int, group: int, opcode: int, mode: int, payload: bytes = b"") -> bytes:
    """Build the A5 5A message with the CRC-8 of the body."""
    body = bytes((address, len(payload), group, opcode, mode)) + payload
    crc = 0
    for octet in body:
        crc ^= octet
        for _ in range(8):
            crc = ((crc << 1) ^ (0x07 if crc & 0x80 else 0)) & 0xFF
    return b"\xa5\x5a" + bytes((crc,)) + body


def legacy(word: int, kind: int = 0) -> bytes:
    """The 05 02 carrier with a type byte for DOT save and lock commands."""
    normal = keeson.p2(word, "p2_side")
    return normal if kind == 0 else normal[:-1] + bytes((kind,))


LEGACY_QUERY: Final = bytes.fromhex("00b0")


@dataclass(frozen=True, slots=True)
class Report:
    address: int
    group: int
    opcode: int
    mode: int
    payload: bytes
    nested: bool = False


@dataclass(frozen=True, slots=True)
class Broadcast:
    records: tuple[Report, ...]
    complete: bool


def reports(data: bytes) -> Iterator[Report]:
    """Yield a direct notification or the complete records in a broadcast."""
    if len(data) < 8 or data[:2] != b"\xa5\x5a":
        return
    address, size, group, opcode, mode = data[3:8]
    if len(data) < 8 + size:
        return
    if (group, opcode) != (Group.INFO, 0xF0):
        payload = (
            data[8 : 8 + size]
            if group == Group.INFO and opcode in (0x16, 0x17, 0x19, 0x20)
            else data[8:]
        )
        yield Report(address, group, opcode, mode, payload)
        return
    yield from parse_broadcast(data[: 8 + size]).records


def parse_broadcast(data: bytes) -> Broadcast:
    """Decode the complete TLVs in a seating broadcast and report truncation."""
    address, mode = data[3], data[7]
    records: list[Report] = []
    offset = 9
    while offset + 3 <= len(data):
        group, opcode, length = data[offset : offset + 3]
        start = offset + 3
        end = start + length
        if end > len(data):
            break
        records.append(Report(address, group, opcode, mode, data[start:end], nested=True))
        offset = end
    # Some receivers report a short outer size, even with complete trailing TLVs.
    return Broadcast(tuple(records), offset == len(data) and offset >= 8 + data[4])


def _version_text(data: bytes) -> str | None:
    return data.decode("latin-1").strip() or None


@dataclass(frozen=True, slots=True)
class Version:
    address: int | None
    uid: int | None = None
    hardware: str | None = None
    software: str | None = None


def versions(row: Report) -> Iterator[Version]:
    """Decode addressed version records, preserving a parsed prefix of a list."""
    if row.group != Group.INFO or not row.payload:
        return
    address = row.address if row.address in (1, 2) else None
    data = row.payload
    if row.opcode in (0x19, 0x20):
        text = _version_text(data)
        if text is None:
            return
        yield (
            Version(address, software=text)
            if row.opcode == 0x19
            else Version(address, hardware=text)
        )
        return
    if row.opcode not in (0x16, 0x17):
        return
    count, offset = (data[0], 1) if row.opcode == 0x17 else (1, 0)
    if count != 1:
        address = None
    for _ in range(count):
        if offset + 3 > len(data):
            return
        uid = int.from_bytes(data[offset : offset + 2], "big")
        start = offset + 3
        end = start + data[start - 1]
        if end >= len(data):
            return
        hardware = _version_text(data[start:end])
        offset = end + 1 + data[end]
        if offset > len(data):
            return
        software = _version_text(data[end + 1 : offset])
        if row.opcode == 0x17 or hardware is not None or software is not None:
            yield Version(address, uid, hardware, software)


@dataclass(frozen=True, slots=True)
class Countdown:
    on: bool
    duration: int
    remaining: int
    intensity: int
    mode: int | None = None
    channel: int | None = None


def countdown(data: bytes, *, air: bool = False) -> Countdown | None:
    if len(data) < (6 if air else 4):
        return None
    return Countdown(
        data[0] == 1,
        data[1],
        min(data[1], data[2]),
        data[3],
        *(data[4:6] if air else ()),
    )


@dataclass(frozen=True, slots=True)
class Sonic:
    on: bool
    bluetooth: int
    tws: int
    mute: bool
    playing: bool
    volume: int
    bass: int
    treble: int
    light: int
    intensities: tuple[int, ...]
    mode: int

    @property
    def stereo_role(self) -> str:
        return ("single", "primary", "primary", "secondary", "secondary")[self.tws]

    @property
    def stereo_peer_connected(self) -> bool:
        return self.tws in (2, 4)


@dataclass(frozen=True, slots=True)
class SonicReport:
    online: bool = False
    cache: tuple[int, ...] | None = None
    state: Sonic | None = None


def sonic(
    data: bytes, *, resolved: bool, elapsed_ms: float, tone_minimum: int = 1
) -> SonicReport:
    """The online flag, active-seat cache, and full state have separate bounds."""
    if not resolved or len(data) < 17 or elapsed_ms < 2700:
        return SonicReport()
    if data[1] > 2 or data[2] > 4:
        return SonicReport(online=True)
    end = 15 + data[14]
    if end > len(data):
        return SonicReport(online=True)
    intensities = tuple(min(value, 100) for value in data[15:end])
    if len(data) <= end + 1:
        return SonicReport(online=True, cache=intensities)
    return SonicReport(
        online=True,
        cache=intensities,
        state=Sonic(
            data[0] == 1,
            data[1],
            data[2],
            data[4] == 1,
            data[5] == 1,
            min(16, data[6]),
            min(100, max(tone_minimum, data[11])),
            min(100, max(tone_minimum, data[12])),
            data[13] if data[13] <= 2 else 0,
            intensities,
            min(2, data[end + 1]),
        ),
    )
