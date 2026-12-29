"""Okin CB37 commands and queries shared by Calma, Easy Rest and the Nowsleep remotes.

Commands start with ``AA`` and queries with ``2A``. The Nowsleep remotes also
send their keys and presets, but not a save, behind the query header.
"""

from typing import Final


def _command(group: int, operation: int, *payload: int) -> bytes:
    return bytes((0xAA, 0, 0, group, operation, len(payload), *payload))


def _query(group: int, operation: int, *payload: int) -> bytes:
    return bytes((0x2A, 0, 0, group, operation, *payload))


def configuration(page: int) -> bytes:
    return _query(5, 0x81, 9, 1 << (page - 1), 0xFF, 0xFF, 0, 0, 0x22, 0x25, 0x12, 0x4B)


FLAT: Final = _command(1, 3, 9)
STOP: Final = _command(1, 2)
QUERY_ALARM: Final = _query(3, 0x81, 1, 0)
QUERY_CONFIG: Final = configuration(1)
QUERY_SOFTWARE: Final = _query(5, 0x82, 0)
QUERY_LIGHT: Final = _query(4, 0x81, 0)
QUERY_MASSAGE: Final = _query(2, 0x81, 1, 1)
LIGHT_CYCLE: Final = _command(4, 2, 1, 1, 1)


def motion(mask: int) -> bytes:
    return _command(1, 1, *mask.to_bytes(4, "little"))


def light(mode: int, value: int, rgb: tuple[int, int, int] = (0, 0, 0), level: int = 0) -> bytes:
    return _command(4, 1, mode, value, *rgb, level)


def massage(key: int) -> bytes:
    return _command(2, 1, key)


def remote_key(mask: int) -> bytes:
    return _query(1, 1, 4, *mask.to_bytes(4, "little"))


def remote_preset(position: int) -> bytes:
    return _query(1, 3, 1, position)


def save_position(position: int) -> bytes:
    """Store the current position. Its number is the recall number plus 0x20."""
    return _command(1, 5, position + 0x20)


def parse_save_reply(data: bytes, position: int) -> bool | None:
    """Whether the bed stored ``position``, or None when this answers something else.

    The bed answers with a status, where zero means saved, or echoes the command.
    """
    if data == save_position(position):
        return True
    if len(data) not in (6, 7) or data[0] != 0x2A or data[2:5] != b"\x00\x01\x05":
        return None
    if data[5] != len(data) - 6 or data[6:] not in (b"", bytes((position + 0x20,))):
        return None
    return data[1] == 0


def clock(fields: tuple[int, int, int, int, int, int, int], timezone_hours: int) -> bytes:
    return _command(3, 1, *fields, timezone_hours & 0xFF)


def alarm(fields: tuple[int, int, int], enabled: bool, hour: int, minute: int) -> bytes:
    return _command(3, 2, *fields, int(enabled), hour, minute, 0, 0)


def holds_key(frame: bytes) -> bool:
    """Whether the frame starts a preset or presses a motor key, and so needs a release."""
    if frame[3:4] != b"\x01":
        return False
    return frame[4:5] == b"\x03" or (frame[4:5] == b"\x01" and any(frame[6:]))


def software_version(data: bytes) -> str | None:
    """Decode Common's version reply once the full fixed-width value is present."""
    if len(data) < 38 or data[3:5] != b"\x05\x82":
        return None
    return data[6:38].decode("latin-1").strip("\x00 \t\r\n")


def configuration_notice(data: bytes) -> tuple[int, int] | None:
    """Return the received page and the advertised page mask, when present."""
    if len(data) < 20 or data[3:5] != b"\x05\x81":
        return None
    return data[7], data[6]
