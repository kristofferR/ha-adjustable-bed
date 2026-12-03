"""The Vibra Sonic accessory's A5/01 additive-check frames."""

from typing import Final

from bleak.uuids import normalize_uuid_16

SERVICE: Final = normalize_uuid_16(0xAB00)
WRITE: Final = normalize_uuid_16(0xAB01)
NOTIFY: Final = normalize_uuid_16(0xAB02)


def command(word: int) -> bytes:
    """Encode an unsigned three-byte action and the low byte of its sum."""
    if not 0 <= word <= 0xFFFFFF:
        raise ValueError("Vibra Sonic command must fit in three bytes")
    body = b"\xa5\x01" + word.to_bytes(3, "big")
    return body + bytes((sum(body) & 0xFF, 0xFB))
