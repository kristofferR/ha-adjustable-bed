"""HomeLink's BroadLink advertising format. Values exclude the AD header and company ID."""

from __future__ import annotations

import hashlib
import struct
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Final

COMPANY: Final = 0xFFF0
_MASK = bytes.fromhex("5e367bc4")
_PREFIX = bytes.fromhex("8ef0aac34383")
_NEW = bytes.fromhex("a55a")


def family_key(identifier: str, *, legacy: bool) -> bytes:
    """Use the owner's selected source family. Never persist its identifier."""
    if not identifier:
        raise ValueError
    if legacy:
        units = [value for (value,) in struct.iter_unpack("<H", identifier.encode("utf-16-le"))]
        digits = "".join(
            str(1 + sum(units[i : i + 3]) % 9) if i + 2 < len(units) else "1" for i in range(8)
        )
        return bytes.fromhex(digits)
    digest = hashlib.sha256(identifier.encode()).digest()
    folded = bytearray(4)
    for i, value in enumerate(digest):
        folded[i % 4] ^= value
    return bytes(folded)


def _whitening_mask() -> bytes:
    # Channel 37, with the first 120 bits skipped.
    state = 0b1010011
    mask = bytearray(39)
    for bit in range(39 * 8):
        mask[bit // 8] |= (state >> 6) << (bit % 8)
        state = ((state << 1) & 127) ^ (0x11 if state & 64 else 0)
    return bytes(mask[15:])


_WHITEN = _whitening_mask()


def _xor(data: bytes, key: bytes) -> bytes:
    return bytes(value ^ key[i % len(key)] for i, value in enumerate(data))


def _short(inner: bytes) -> bytes:
    # Reflected CRC-16 over the radio address and the masked contents.
    packet = _PREFIX + inner
    crc = 0xFFFF
    for byte in packet[3:]:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    return _xor(packet + (crc ^ 0xFFFF).to_bytes(2, "little"), _WHITEN)


def angles(back: int, foot: int) -> bytes:
    return bytes((4, 1, back, 5, 1, foot))


@dataclass(slots=True)
class Sender:
    """Sequence belongs to the advertising session, including discovery and queries."""

    previous: int = field(default_factory=lambda: int(time.time() * 1000) % 256)
    count: int = 0

    def _sequence(self, high: int) -> int:
        self.count += 1
        if high > 1 and self.count <= 5:
            return (self.previous + 10) % 255
        self.previous = self.previous % 255 + 1
        return self.previous

    def discover(self) -> bytes:
        seq = self._sequence(0)
        return _short(_xor(bytes((0, seq, 255, seq - 1)) + bytes(12), _MASK))

    def _frame(self, address: int, key: bytes, data: bytes, *, register: bool = False) -> bytes:
        if not 1 <= address <= 4095 or len(key) != 4:
            raise ValueError
        high = address >> 8
        header = bytes(((0x20 if register else 0xD0) | high, self._sequence(high), key[3]))
        checksum = (sum(header) + sum(data)) & 255
        inner = _xor(header + bytes([checksum]), _MASK) + _xor(data, key)
        if len(data) == 12:
            return _short(inner)
        return _xor((_NEW[::-1] if high else _NEW) + inner, _WHITEN)

    def register(self, address: int, key: bytes, pending: Pending) -> bytes:
        if not 1 <= address <= 254 or len(key) != 4 or len(pending.did) != 6:
            raise ValueError
        data = pending.did + bytes((address, 1)) + key
        return self._frame(address, pending.temporary, data, register=True)

    def control(self, address: int, key: bytes, command: bytes) -> bytes:
        if len(command) not in (3, 6):
            raise ValueError
        data = bytes((0x12 + len(command) * 16, address & 255)) + command
        return self._frame(address, key, data.ljust(18 if address > 256 else 12, b"\0"))

    def query(
        self, address: int, key: bytes, *, setup: bool, others: tuple[int, ...] = ()
    ) -> bytes:
        """Encode one 104-bit bucket. A single selected bed uses only the base bit."""
        low = address & 255
        data = bytearray((0, 64, 15 if setup else 0, 0, low)) + bytearray(13)
        for member in (address, *others):
            offset = member - address
            if not 0 <= offset < 104 or member >> 8 != address >> 8:
                raise ValueError
            if member & 255:
                data[5 + offset // 8] |= 1 << (offset % 8)
        return self._frame(address, key, bytes(data))


@dataclass(frozen=True, slots=True, repr=False)
class Pending:
    did: bytes
    model: int
    temporary: bytes


@dataclass(frozen=True, slots=True)
class Heartbeat:
    address: int
    group: int
    version: str


@dataclass(frozen=True, slots=True, repr=False)
class State:
    address: int
    group: int
    data: bytes


class Receiver:
    """Decode one selected scanner's manufacturer values, including old upload records."""

    def __init__(self) -> None:
        self._recent: deque[bytes] = deque(maxlen=5)
        self._previous = 0

    def parse(self, value: bytes, key: bytes | None = None) -> Pending | Heartbeat | State | None:
        if len(value) not in (16, 24) or value in self._recent:
            return None
        new = len(value) == 24 and value.startswith(_NEW)
        frame = value[2:] if new else value
        if not new and len(value) == 24 and value.startswith(_xor(_PREFIX, _WHITEN)):
            frame = _xor(value, _WHITEN)[6:22]
        header = _xor(frame[:4], _MASK)
        if not new and header[1] == self._previous:
            return None
        reply = self._decode(frame, header, new, key)
        if reply is not None:
            self._recent.append(value)
            if not new:
                self._previous = header[1]
        return reply

    @staticmethod
    def _decode(
        frame: bytes, header: bytes, new: bool, key: bytes | None
    ) -> Pending | Heartbeat | State | None:
        kind = (header[0] >> 4) & 7
        if kind == 1 and len(frame) in (16, 22):
            return Pending(frame[4:10], int.from_bytes(frame[10:12], "little"), frame[12:16])
        if key is None or len(key) != 4 or (kind != 4 and (new or kind != 3)):
            return None
        data = _xor(frame[4:16] if kind == 3 else frame[4:], key)
        if (sum(header[:3]) + sum(data)) & 255 != header[3]:
            return None
        base = (header[0] & 15) << 8
        if kind == 3:
            if data[0] & 15 != 4:
                return None
            patch = int.from_bytes(data[10:12], "little")
            build = int.from_bytes(data[6:10], "little")
            version = f"{data[3]}.{data[4]}.{patch}.{build}.{data[5]}"
            return Heartbeat(base + data[1], data[2], version)
        count, group = divmod(data[2], 16)
        if not new:
            # Signed Java length. Old reports can end a query but never carry angles.
            return State(data[0], 0, data[3 : 3 + count]) if count < 8 else None
        if group in (1, 10, 12, 13, 14, 15):
            return None
        return State(base + data[0], group, data[3 : 3 + (count or 15)])


@dataclass(frozen=True, slots=True, repr=False)
class Readings:
    weight: int
    body_move: int
    heart_rate: int
    breathing_rate: int
    sleep_depth: int
    sleep_state: int
    apnea_count: int
    error: int
    on_bed: int
    auto_drive: int
    back: int
    foot: int
    ota_version: int
    ota_status: int
    ota_type: int


def readings(data: bytes) -> Readings | None:
    if len(data) < 14:
        return None
    return Readings(int.from_bytes(data[:2], "big"), *data[2:14], data[13] >> 1, data[13] & 1)
