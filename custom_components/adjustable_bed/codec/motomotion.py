"""HHC ``$#`` wire codec: the MotoMotion, MotoSleep and Power Bob apps.

The forms come from MotoMotion 3.1.9; MotoSleep
5.1.5 and Power Bob 2.0.3 send the ASCII, binary and letter forms.
VivaSleep 1.0.4 also uses the UTF-16 low-byte writer and variable-width decimal
fields. Its accumulated digit/space token offsets stay in its profile.

- ASCII command: ``$#``, then the command, the parameter and the XOR of their
  decimal digits, each as five decimal digits, then ``R\\r``.
- ErgoBed Control's local clock uses variable-width decimal fields, the same
  digit XOR, and ``A\\r``.
- Binary command: ``$#``, the command and parameter as big-endian 16-bit words,
  the XOR of those four bytes, then ``A\\r``.
- Music: ``$#``, a channel letter (M, T, B or V), two decimal digits, ``\\r``.
- Position: ``AIOK``, then head, lumbar, back, base and tilt as saturating
  big-endian 16-bit words, then ``R\\r``.
- Binding: eight raw random bytes from 0 to 254, on the binding role.
- Letter: ``$`` and one command letter, or wrapped as ``$#$`` letter ``R\\r``.

Plus two fixed frames: the letter ``$z`` before the timer setting, and the
unpair command ``$#`` A(500, 12345).

Which commands a panel sends, its name flags and its timing belong to the
profiles (``profiles/motomotion.py``, ``profiles/motosleep.py``) and the
controllers, never to this module.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import reduce
from operator import xor
from typing import Final, Literal


def ascii_command(command: int, parameter: int = 0) -> bytes:
    digits = str(command) + str(parameter)
    if not digits.isascii() or not digits.isdecimal():
        raise ValueError("MotoMotion ASCII fields must be nonnegative decimal integers")
    return decimal_fields(f"{command:05d}", f"{parameter:05d}")


def decimal_fields(left: str, right: str, *, record_type: Literal["R", "A"] = "R") -> bytes:
    """Encode decimal strings without changing their widths."""
    digits = left + right
    if not digits.isascii() or not digits.isdecimal():
        raise ValueError("HHC fields must contain decimal digits")
    checksum = reduce(xor, (ord(c) - 48 for c in digits), 0)
    return f"$#{left}{right}{checksum:05d}{record_type}\r".encode("ascii")


def short_transport(command: str, *, wrapped: bool) -> bytes | None:
    """HHC ASCII writer, including M query suppression and literal dollars."""
    if command in ("", "null") or (wrapped and command == "$z"):
        return None
    if wrapped:
        if not command.startswith("$#"):
            command = "$#" + command
        if not command.endswith("R\r"):
            command += "R\r"
    return command.encode("ascii")


def utf16_transport(command: str, *, wrapped: bool) -> bytes | None:
    """The HHC writer's UTF-16 codeUnits-to-Uint8List narrowing, without UTF-8."""
    if command in ("", "null") or wrapped and command == "$z":
        return None
    if wrapped:
        if not command.startswith("$#"):
            command = "$#" + command
        if not command.endswith("R\r"):
            command += "R\r"
    return command.encode("utf-16-le", errors="surrogatepass")[::2]


def decimal_tokens(data: bytes) -> tuple[str, ...]:
    """Filter an accumulated HHC buffer to ASCII digits/spaces and split literally.

    Interior empty tokens matter. This does not frame notifications, validate
    checksums or assign fields; those are app-specific responsibilities.
    """
    text = "".join(chr(value) for value in data if value == 32 or 48 <= value <= 57)
    return tuple(text.strip().split(" "))


def binary_command(command: int, parameter: int = 0) -> bytes:
    if command < 0:
        raise ValueError("Negative MotoMotion command")
    body = (command & 65535).to_bytes(2, "big") + (parameter & 65535).to_bytes(2, "big")
    return b"$#" + body + bytes((reduce(xor, body), 65, 13))


def music_command(letter: str, value: float) -> bytes:
    if letter not in ("M", "T", "B", "V"):
        raise ValueError("Unknown music channel")
    return f"$#{letter}{int(value):02d}\r".encode("ascii")


def wrapped_music_commands(records: Iterable[tuple[str, int]]) -> bytes:
    """Frame the MotoSleep mixer's records as one acknowledged write."""
    return b"".join(music_command(channel, value) for channel, value in records) + b"R\r"


def u16(value: int) -> int:
    return min(65535, max(0, value))


@dataclass(frozen=True)
class Position:
    head: int
    base: int
    back: int
    lumbar: int
    tilt: int

    def to_bytes(self) -> bytes:
        return (
            b"AIOK"
            + b"".join(
                u16(v).to_bytes(2, "big")
                for v in (self.head, self.lumbar, self.back, self.base, self.tilt)
            )
            + b"R\r"
        )


def binding_code(draws: Iterable[int]) -> bytes:
    """The binding frame: the app's eight random draws, each 0..254, as raw bytes."""
    code = bytes(draws)
    if len(code) != 8 or max(code) > 254:
        raise ValueError("A MotoMotion binding code is eight bytes from 0 to 254")
    return code


def letter_command(letter: str, *, wrapped: bool = False) -> bytes:
    if len(letter) != 1 or not letter.isascii():
        raise ValueError("An HHC letter command is one ASCII character")
    frame = b"$" + letter.encode("ascii")
    return b"$#" + frame + b"R\r" if wrapped else frame


TIMER_PREFIX: Final = letter_command("z")
UNPAIR: Final = ascii_command(500, 12345)
