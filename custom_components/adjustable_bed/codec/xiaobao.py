"""Ordinary XiaoBao position, recall and STOP frames."""

from typing import Final

_PREFIX: Final = b"\xaa\x00\x00\x01"
STOP: Final = _PREFIX + b"\x02\x00"


def position(word: int) -> bytes:
    """Encode a little-endian position key, including neutral release at zero."""
    return _PREFIX + b"\x01\x04" + word.to_bytes(3, "little") + b"\x00"


def recall(slot: int) -> bytes:
    """Encode a recall selector supplied by the app profile."""
    return _PREFIX + bytes((3, 1, slot))
