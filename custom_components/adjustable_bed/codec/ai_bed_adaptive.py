"""AI Bed and MPE adaptive mattress AES/CRC commands and monitor reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import Literal

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

type Mode = Literal["auto", "sleep_aid", "floating"]
COMMAND_PREFIX = b"\xaa\x10\x15"
_CIPHER = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB())


class AdaptiveChecksumError(ValueError):
    """The app cannot serialize this three-digit, zero-padded checksum."""


def _tables() -> tuple[tuple[int, ...], tuple[int, ...]]:
    high, low = [], []
    for i in range(256):
        value = i
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
        high.append(value >> 8)
        low.append(0x7F if i == 6 else value & 255)
    return tuple(high), tuple(low)


HIGH, LOW = _tables()


def crc(data: bytes) -> int:
    high = low = 255
    for byte in data:
        index = (byte ^ low) & 255
        low, high = high ^ LOW[index], HIGH[index]
    return high << 8 | low


def crc_bytes(value: int) -> bytes:
    """Keep the shipped single-zero padding and odd-length failure."""
    text = format(value, "X")
    if len(text) < 4:
        text = "0" + text
    if len(text) % 2:
        raise AdaptiveChecksumError("Adaptive command CRC cannot be serialized")
    return bytes.fromhex(text)[::-1]


def frame(plain: bytes, prefix: bytes) -> bytes:
    pad = padding.PKCS7(128).padder()
    padded = pad.update(plain) + pad.finalize()
    encrypt = _CIPHER.encryptor()
    body = prefix + encrypt.update(padded) + encrypt.finalize()
    return body + crc_bytes(crc(body))


def manual(values: tuple[int, ...], use_1b: bool) -> bytes:
    if len(values) != 12:
        raise ValueError("Manual builder requires twelve values")
    prefix = bytes.fromhex("1b1a62" if use_1b else "31308b")
    slots = b"".join(bytes((0, value)) if value > 0 else b"\xff\xff" for value in values)
    return frame(prefix + slots, b"\xaa\x10\x25")


def mode(name: Mode, side: int, enabled: bool) -> bytes:
    slot, value = {"auto": (0, 1), "sleep_aid": (1, 1), "floating": (1, 2)}[name]
    first_tag = 0x69 if side == 1 and enabled else 0x68
    plain = bytearray((11, 5, first_tag, 255, 255, 255, 5, 0x69, 255, 255, 255))
    plain[3 + 5 * side + slot] = value if enabled else 0
    return frame(bytes(plain), COMMAND_PREFIX)


def adjustment(setting: int) -> bytes:
    return frame(bytes((5, 4, 0x75, setting, 255)), COMMAND_PREFIX)


def schedule(start: time, end: time) -> bytes:
    return frame(bytes((11, 10, 0x58, end.hour, end.minute, start.hour, start.minute,
                        255, 255, 255, 255)), COMMAND_PREFIX)


def heartbeat() -> bytes:
    return frame(b"\x03\x1b\x00", COMMAND_PREFIX)


def decrypt_report(packet: bytes) -> bytes | None:
    """Strip the header and trailer as the app does, then decrypt and unpad."""
    data = packet[3:-2]
    if not data or len(data) % 16:
        return None
    decrypt = _CIPHER.decryptor()
    plaintext = decrypt.update(data) + decrypt.finalize()
    unpad = padding.PKCS7(128).unpadder()
    try:
        return unpad.update(plaintext) + unpad.finalize()
    except ValueError:
        return None


class Receiver:
    """Two-fragment feedback and short-terminated monitor collection per live link."""

    def __init__(self) -> None:
        self._last: bytes | None = None
        self._feedback_remaining: int | None = None
        self._monitor = bytearray()

    def receive(self, chunk: bytes) -> bytes | None:
        if chunk == self._last:
            return None
        self._last = chunk
        # Both apps search the lowercase hex text, so a match may straddle bytes.
        if COMMAND_PREFIX.hex() in chunk.hex():
            self._feedback_remaining = 2
        if self._feedback_remaining is not None:
            if self._feedback_remaining:
                self._feedback_remaining -= 1
            else:
                # The third notification triggers the app's log-only feedback branch.
                self._feedback_remaining = None
                self._monitor.clear()
            return None
        if len(chunk) > 20:
            return None
        self._monitor.extend(chunk)
        if len(chunk) == 20:
            if len(self._monitor) > 260:
                # Also bound a stream whose terminating short fragment never arrives.
                self._monitor.clear()
            return None
        packet = bytes(self._monitor)
        # The apps keep collecting only while the assembled hex contains 1a62
        # and the stripped payload stays under 255 bytes. Either way, they decrypt.
        if "1a62" not in packet.hex() or len(packet[3:-2]) >= 255:
            self._monitor.clear()
        return decrypt_report(packet)


def _window(text: str, token: str, size: int) -> bytes:
    start = text.find(token)
    if start < 0 or len(text) - start < size * 2:
        return b""
    return bytes.fromhex(text[start : start + size * 2])


def _words(raw: bytes) -> tuple[int, ...]:
    return tuple(int.from_bytes(raw[index : index + 2], "big") for index in range(0, len(raw), 2))


@dataclass(frozen=True, slots=True)
class Monitor:
    left_modes: tuple[int, ...]
    right_modes: tuple[int, ...]
    countdowns: tuple[int, ...]
    manual: tuple[int, ...]
    hardness: tuple[int, ...]
    secondary: tuple[int, ...]


def parse_monitor(plaintext: bytes, *, h122: bool) -> Monitor:
    """Match the app's first hex-string occurrence, including odd-nibble matches."""
    text = plaintext.hex()
    left = _window(text, "68", 4)
    right = _window(text, "69", 4)
    countdown = _window(text, "6c", 8)
    manual = _window(text, "1a62", 26) if h122 else b""
    hardness = _window(text, "8c", 25)
    secondary = _window(text, "63", 25) if h122 else b""
    # Each mode byte is parsed as two radix-16 digits, so FF stays 255.
    return Monitor(
        tuple(left[1:]),
        tuple(right[1:]),
        (*_words(countdown[2:4]), *_words(countdown[5:7])),
        _words(manual[2:]),
        tuple(15 if value == 65535 else min(300, value) for value in _words(hardness[1:])),
        tuple(min(300, value) for value in _words(secondary[1:])),
    )
