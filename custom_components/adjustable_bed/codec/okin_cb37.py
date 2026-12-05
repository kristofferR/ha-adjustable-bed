"""Okin CB37 commands and queries shared by Calma and Easy Rest."""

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


def motion(mask: int) -> bytes:
    return _command(1, 1, *mask.to_bytes(4, "little"))


def clock(fields: tuple[int, int, int, int, int, int, int], timezone_hours: int) -> bytes:
    return _command(3, 1, *fields, timezone_hours & 0xFF)


def alarm(fields: tuple[int, int, int], enabled: bool, hour: int, minute: int) -> bytes:
    return _command(3, 2, *fields, int(enabled), hour, minute, 0, 0)
