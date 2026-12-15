"""iCtrl X1: FF, length including the sum, 81 payload and its low-byte sum."""

from typing import Final

SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fff3-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fff6-0000-1000-8000-00805f9b34fb"


def _frame(body: bytes) -> bytes:
    return bytes((0xFF, len(body) + 1)) + body + bytes((sum(body) & 255,))


QUERY: Final = _frame(b"\x81\xcc")
STOP: Final = _frame(b"\x81\xaa\xf5\x00")
DIRECTIONS: Final = {
    "back_up": 1,  # Recline
    "back_down": 2,  # Upright
    "lumbar_up": 4,
    "lumbar_down": 8,
    "head_up": 16,
    "head_down": 32,
}


def movement(control: str) -> bytes:
    return _frame(bytes((0x81, 0xAA, 0xF5, DIRECTIONS[control])))


def target(position: bytes) -> bytes:
    if len(position) != 6:
        raise ValueError("Expected six position bytes")
    return _frame(b"\x81\xaa\xfa" + position)


def snapshot(data: bytes) -> bytes | None:
    """The app reads an opaque slice, with no header or checksum validation."""
    return data[3:9] if len(data) >= 9 and data[1] == 0x0E else None


TERMINATED: Final = bytes.fromhex("ff0501aafaffa4")
PREFIX_END: Final = bytes.fromhex("ff0501aafaee93")
SUFFIX_END: Final = bytes.fromhex("ff0501aafaeea8")


def restores_controls(data: bytes) -> bool:
    """The two endpoint markers only apply at their respective offsets."""
    return (
        0 < len(data) < 7
        or data[:7] in (TERMINATED, PREFIX_END)
        or (len(data) == 19 and data[12:] in (TERMINATED, SUFFIX_END))
    )
