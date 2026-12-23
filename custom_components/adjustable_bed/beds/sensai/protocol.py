"""SensAI record layouts over the Stareep MI carrier."""

from datetime import datetime, time, timedelta, timezone
from typing import Final

from ...codec.stareep_mi import app_frame
from ...profiles.sensai import SIDES, Side

SETTINGS: Final = app_frame(b"\x34\x00")
VERSIONS: Final = app_frame(b"\x35\x00")
RESET_LIMITS: Final = app_frame(b"\x67\xaa")
ZONE_ORDER: Final = (0, 1, 3, 4, 5, 2)
_WORD_ORDER: Final = (0, 1, 5, 2, 3, 4)


def clock(now: datetime) -> bytes:
    seconds = int(now.replace(tzinfo=timezone(timedelta(hours=8))).timestamp())
    return app_frame(b"\x12" + seconds.to_bytes(4, "big", signed=True))


def child_lock(enabled: bool) -> bytes:
    return app_frame(bytes((0x8D, enabled)))


def limit(operation: int, axis: int) -> bytes:
    return app_frame(bytes((0x74, operation, axis)))


def paired(op: int, side: Side, value: int) -> bytes:
    return app_frame(bytes((op, value, 255) if side == "left" else (op, 255, value)))


def motor(side: Side, axis: str, level: int) -> bytes:
    # Even the four-motor UI writes both foot targets in the second slot.
    data = bytearray(b"\xff" * 4)
    data[1 if axis == "foot" else SIDES.index(side) * 2] = level
    return app_frame(b"\x18" + data)


def air(side: Side, field: int, value: int) -> bytes:
    data = bytearray(b"\xff" * 3)
    data[field] = value
    return app_frame(bytes((0x68 + SIDES.index(side),)) + data)


def pressure_format(op: int, payload: bytes, previous: int) -> int:
    # The selector scans the full record's hex string, including the payload.
    record = bytes((len(payload) + 2, op)).hex() + payload.hex()
    if previous != 0x62 and "1a62" in record:
        return 0x62
    if previous != 0x8B and "2a8b" in record:
        return 0x8B
    return previous


def firmness(op: int, count: int, zones: set[int], value: int) -> bytes:
    order = range(3) if count == 3 else _WORD_ORDER if op == 0x62 else ZONE_ORDER
    slots = {index // count * count + order[index % count] for index in zones}
    level = value.to_bytes(2, "big")
    if op == 0x62:
        return app_frame(b"\x62" + b"".join(level if i in slots else b"\xff\xff" for i in range(12)))
    mask = sum(1 << slot for slot in slots)
    return app_frame(b"\x8b" + b"\xff" * 40 + mask.to_bytes(4, "big") + level)


def warmth(zone: int, temperature: int, minutes: int) -> bytes:
    return app_frame(
        bytes((0x66, zone)) + b"\xff" * 7 + bytes((temperature,)) + minutes.to_bytes(2, "big")
    )


def knead(side: Side, offset: int, value: int, gear: int = 1) -> bytes:
    data = bytearray(b"\xff" * 26)
    start = 13 * SIDES.index(side)
    data[start + offset] = value
    if offset == 8:
        data[start + 10] = gear
    return app_frame(b"\x7e" + data)


def pad(op: int, side: Side, value: int) -> bytes:
    prefix = bytes((op, SIDES.index(side)))
    if op == 0xE3:
        return app_frame(prefix + b"\xff" * 8 + value.to_bytes(2, "big"))
    return app_frame(prefix + bytes((value,)))


def sleep_window(side: Side, start: time, end: time) -> bytes:
    fields = bytes((end.hour, end.minute, start.hour, start.minute))
    unused = b"\xff" * 4
    return app_frame(b"\x58" + (fields + unused if side == "left" else unused + fields))


def alarms(side: Side, slots: bytes) -> bytes:
    return app_frame(bytes((0x6A + SIDES.index(side),)) + slots)
