"""The Stareep MI AA10 carrier, commands and notification elements."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Final

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_HEADER: Final = b"\xaa\x10"
_CIPHER: Final = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB())
_BLOCK_BYTES: Final = 16
_MOTOR_STATE_OPS: Final = frozenset({0x81, 0x53})


class Motion(IntEnum):
    """A command for exactly one motor slot."""

    STOP = 0
    RAISE = 1
    LOWER = 2


class Preset(IntEnum):
    """Recall modes in the common MI home controls."""

    TV = 1
    ZERO_G = 3
    CRADLE_SLEEP = 5
    FLAT = 6
    READING = 9
    FLEXIBLE_WAKE_UP = 0x0D


class ComfortMode(IntEnum):
    """A paired set of comfort settings in one MI frame."""

    RELAX_AFTER_STANDING = 0x11
    EDEMA_RELIEF = 0x12


def _crc(body: bytes) -> int:
    crc = 0xFFFF
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def _trailer(body: bytes) -> bytes:
    digits = f"{_crc(body):x}"
    if len(digits) < 4:
        digits = "0" + digits
    # Android drops an unpaired nibble and puts a lone byte at the end.
    if len(digits) < 4:
        return bytes((0, int(digits[:2], 16)))
    return bytes.fromhex(digits)[::-1]


def _message(elements: tuple[bytes, ...]) -> bytes:
    body = b"".join(bytes((len(element) + 1,)) + element for element in elements)
    return bytes((len(body) + 1,)) + body


def _encrypt(plain: bytes, cipher: Cipher[modes.ECB]) -> bytes:
    padder = padding.PKCS7(128).padder()
    encryptor = cipher.encryptor()
    return encryptor.update(padder.update(plain) + padder.finalize()) + encryptor.finalize()


def seal(plain: bytes, *, cipher: Cipher[modes.ECB] = _CIPHER) -> bytes:
    """Encrypt plaintext that already carries its lengths. SleepyQ has its own key."""
    sealed = _encrypt(plain, cipher)
    packet = _HEADER + bytes((len(sealed) + 5,)) + sealed
    return packet + _crc(packet).to_bytes(2, "little")


def frame(*elements: bytes) -> bytes:
    """Build a frame with whole cipher blocks and both checksum bytes.

    The Stareep app's own sender loses leading zero bytes. That fault is not copied.
    """
    return seal(_message(elements))


def app_frame(*elements: bytes) -> bytes:
    """Build a frame as the SensAI and AI MATTRESS apps do, without leading zero bytes."""
    # The apps convert through an unsigned BigInteger before writing the carrier.
    sealed = _encrypt(_message(elements), _CIPHER).lstrip(b"\x00") or b"\x00"
    packet = _HEADER + bytes((len(sealed) + 5,)) + sealed
    return packet + _trailer(packet)


BASE_QUERY: Final = frame(b"\x34\x00", b"\x35\x00")
THERMAL_QUERY: Final = frame(b"\x35\x00")
WRITE_SIZE: Final = len(BASE_QUERY)
STRETCH_RAISE: Final = frame(bytes.fromhex("181014ffff0101"))
STRETCH_FLAT: Final = frame(bytes.fromhex("18000000000101"))
STRETCH_STOP: Final = frame(bytes.fromhex("9200000000"))
LULLABY_OPCODE: Final = 0xA9


class LullabyField(IntEnum):
    """Public fields of the MI30 cradle sync record, in wire order."""

    SYNC = 0
    START_FREQUENCY = 1
    END_FREQUENCY = 2
    MAXIMUM_BRIGHTNESS = 3
    MINIMUM_BRIGHTNESS = 4


def lullaby_settings(values: dict[LullabyField, int]) -> bytes:
    """Change only the fields supplied by the caller."""
    payload = bytearray(b"\xff" * 8)
    for field, value in values.items():
        payload[field] = value
    return frame(bytes((LULLABY_OPCODE,)) + payload)


LULLABY_STANDARD_SETTINGS: Final = {
    LullabyField.START_FREQUENCY: 12,
    LullabyField.END_FREQUENCY: 10,
    LullabyField.MAXIMUM_BRIGHTNESS: 0,
    LullabyField.MINIMUM_BRIGHTNESS: 100,
}
LULLABY_STANDARD: Final = frame(
    bytes((LULLABY_OPCODE, 0xFF, *LULLABY_STANDARD_SETTINGS.values(), 1, 12, 4))
)


def motor(slot: int, motion: Motion) -> bytes:
    """Leave the other slots untouched."""
    if slot not in (0, 1):
        raise ValueError("Expected the back or leg motor slot")
    slots = bytearray(b"\xff" * 4)
    slots[slot] = motion
    return frame(b"\x92" + slots)


def recall(preset: Preset) -> bytes:
    return frame(bytes((0x53, preset, 0xFF)))


def comfort_mode(mode: ComfortMode) -> bytes:
    return frame(bytes((0x68, 0xFF, mode, 0xFF)), bytes((0x69, 0xFF, mode, 0xFF)))


def night_light(on: bool, level: int, minutes: int) -> bytes:
    payload = (
        bytes((1, level)) + (minutes or 0xFFFF).to_bytes(2, "big") if on else b"\x00\xff\xff\xff"
    )
    return frame(b"\xac" + payload)


def night_state(payload: bytes) -> tuple[bool, int | None, int | None] | None:
    if len(payload) < 4 or payload[0] not in (0, 1):
        return None
    minutes = int.from_bytes(payload[2:4], "big")
    return (
        bool(payload[0]),
        payload[1] if payload[1] <= 100 else None,
        minutes if minutes != 0xFFFF else None,
    )


class ThermalSide(IntEnum):
    LEFT = 0
    RIGHT = 1


class ThermalAdjustment(IntEnum):
    NORMAL = 0
    TURBO = 1
    SILENT = 2


@dataclass(frozen=True, slots=True)
class ThermalState:
    powered: bool
    actual: float | None
    target: float | None


def thermal_power(side: ThermalSide, on: bool) -> bytes:
    zones = bytearray(b"\xff\xff")
    zones[side] = int(on)
    return frame(b"\xe0" + zones)


def thermal_target(side: ThermalSide, celsius: float) -> bytes:
    if not 16 <= celsius <= 40:
        raise ValueError("Expected a temperature between 16 and 40 °C")
    return frame(bytes((0xE1, side)) + round(celsius * 10).to_bytes(2, "big"))


def thermal_adjustment(side: ThermalSide, mode: ThermalAdjustment) -> bytes:
    zones = bytearray(b"\xff\xff")
    zones[side] = mode
    return frame(b"\xf0" + zones)


def thermal_adjustment_state(payload: bytes) -> tuple[tuple[ThermalSide, ThermalAdjustment], ...]:
    if len(payload) < 2:
        return ()
    return tuple(
        (side, ThermalAdjustment(payload[side]))
        for side in ThermalSide if payload[side] in ThermalAdjustment
    )


def thermal_state(payload: bytes) -> tuple[ThermalState, ThermalState] | None:
    if len(payload) < 16 or any(power not in (0, 1) for power in payload[:2]):
        return None

    def temperature(offset: int) -> float | None:
        value = int.from_bytes(payload[offset : offset + 2], "big")
        return value / 10 if 160 <= value <= 400 else None

    return (
        ThermalState(bool(payload[0]), temperature(2), temperature(4)),
        ThermalState(bool(payload[1]), temperature(6), temperature(8)),
    )


type Elements = tuple[tuple[int, bytes], ...]


def _elements(frame: bytes, *, allow_partial: bool = False) -> Elements:
    return _decrypt(frame[3:-2], allow_partial=allow_partial)


def unseal(frame: bytes, cipher: Cipher[modes.ECB]) -> Elements:
    """The elements of one complete frame under another app's key."""
    return _decrypt(frame[3:-2], allow_partial=True, slice_total=True, cipher=cipher)


def _decrypt(
    sealed: bytes,
    *,
    allow_partial: bool,
    slice_total: bool = False,
    cipher: Cipher[modes.ECB] = _CIPHER,
) -> Elements:
    if not sealed or len(sealed) % _BLOCK_BYTES:
        return ()
    try:
        decryptor = cipher.decryptor()
        padded = decryptor.update(sealed) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        plain = unpadder.update(padded) + unpadder.finalize()
    except ValueError:
        return ()
    if slice_total and plain:
        plain = plain[:plain[0]]
    return _plain_elements(plain, 1, allow_partial=allow_partial)


def _plain_elements(plain: bytes, width: int, *, allow_partial: bool = False) -> Elements:
    if len(plain) < width or int.from_bytes(plain[:width], "big") != len(plain):
        return ()

    elements = []
    offset = width
    while offset + width < len(plain):
        length = int.from_bytes(plain[offset:offset + width], "big")
        end = offset + length
        if length <= width or end > len(plain):
            break
        elements.append((plain[offset + width], plain[offset + width + 1 : end]))
        offset = end
    return tuple(elements) if allow_partial or offset == len(plain) else ()


def base_state(elements: Elements) -> bool | None:
    states = {
        payload[:2] == b"\x01\x01"
        for opcode, payload in elements
        if opcode in _MOTOR_STATE_OPS and len(payload) >= 4
    }
    return states.pop() if len(states) == 1 else None


class Notifications:
    """Reassemble the app's framed notification stream for one subscription."""

    def __init__(self, *, mattress: bool = False) -> None:
        self._buffer = bytearray()
        self._mattress = mattress

    def feed(self, data: bytes) -> tuple[Elements, ...]:
        if len(self._buffer) + len(data) > 4096:
            self._buffer.clear()
        self._buffer.extend(data)
        packets = []
        while len(self._buffer) >= 3:
            start = self._buffer.find(b"\xaa")
            if start == -1:
                self._buffer.clear()
                break
            del self._buffer[:start]
            if len(self._buffer) < 3:
                break
            kind = self._buffer[1]
            if kind in (0x10, 0x20):
                size = self._buffer[2]
            elif kind == 0x30:
                if len(self._buffer) < 4:
                    break
                size = int.from_bytes(self._buffer[2:4], "big")
            else:
                size = 0
            if size < (4 if kind == 0x30 else 3) or size > 4096:
                del self._buffer[0]
                continue
            if len(self._buffer) < size:
                break
            if self._mattress:
                frame = bytes(self._buffer[:size])
                width = 2 if kind == 0x30 else 1
                elements = ()
                if size >= width + 4 and int.from_bytes(frame[-2:], "little") == _crc(frame[:-2]):
                    elements = (
                        _elements(frame) if kind == 0x10
                        else _plain_elements(frame[2 + width:-2], width)
                    )
            else:
                elements = _elements(bytes(self._buffer[:size]), allow_partial=True) if kind == 0x10 else ()
            if elements:
                packets.append(elements)
            del self._buffer[:size]
        return tuple(packets)


SLEEP_SIGNS: Final = 0x72


class PrivateReports:
    """Find the notifications of one channel that hold sleepers' rates, whole or in part.

    The key is public and each cipher block stands alone, so a fragment is
    private until its frame turns out to be something else.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> bool:
        buffer = self._buffer
        private = False
        continued = bool(buffer)
        buffer.extend(data)
        while (start := buffer.find(_HEADER)) != -1:
            del buffer[:start]
            if len(buffer) < 3:
                return private
            size = buffer[2]
            if size < _BLOCK_BYTES + 5 or size % _BLOCK_BYTES != 5:
                del buffer[0]
                continue
            if len(buffer) < size:
                return True
            if elements := _elements(bytes(buffer[:size]), allow_partial=True):
                private = private or any(op == SLEEP_SIGNS for op, _ in elements)
                del buffer[:size]
            else:
                # Another family's frame, or one cut short that swallowed the start of the next.
                private = private or continued
                del buffer[0]
            continued = False
        # A header can be split between two notifications.
        del buffer[:len(buffer) - buffer.endswith(_HEADER[:1])]
        return private


class BaseNotifications:
    """Decode only MI motor-base reports."""

    def __init__(self) -> None:
        self._stream = Notifications()

    def feed(self, data: bytes) -> tuple[bool, ...]:
        return tuple(
            state
            for elements in self._stream.feed(data)
            if (state := base_state(elements)) is not None
        )


class SensaiNotifications:
    """Only a short continuation dispatches this app's encrypted records."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> Elements:
        if data.startswith(_HEADER):
            self._buffer = bytearray(data[:255]) if len(data) <= 255 else bytearray()
            return ()
        if not self._buffer or not data:
            return ()
        if len(self._buffer) + len(data) > 255:
            self._buffer.clear()
            return ()
        self._buffer.extend(data)
        if len(data) >= 20:
            return ()
        size = self._buffer[2] - 5
        if len(self._buffer) < size:
            size = len(self._buffer) - 5
        if not 0 < size <= len(self._buffer) - 3:
            return ()
        return _decrypt(bytes(self._buffer[3:3 + size]), allow_partial=True, slice_total=True)


def standard_trailer(packet: bytes) -> bytes:
    """AI MATTRESS retains minimal unsigned ciphertext, but always sends both CRC bytes."""
    return packet[:-2] + _crc(packet[:-2]).to_bytes(2, "little")


class MattressNotifications:
    """AI MATTRESS scans for AA10 and resynchronizes one byte after a bad checksum."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> Elements:
        buf = self._buffer
        if len(buf) > 1024:
            buf.clear()
        buf.extend(data)
        records = []
        while buf:
            start = buf.find(_HEADER)
            if start < 0:
                del buf[:len(buf) - int(buf[-1] == 0xAA)]
                break
            del buf[:start]
            if len(buf) < 3:
                break
            size = buf[2]
            if size < 5:
                del buf[:2]
                continue
            if len(buf) < size:
                break
            packet = bytes(buf[:size])
            if standard_trailer(packet) != packet:
                del buf[0]
                continue
            del buf[:size]
            records.extend(_decrypt(packet[3:-2], allow_partial=True, slice_total=True))
        return tuple(records)
