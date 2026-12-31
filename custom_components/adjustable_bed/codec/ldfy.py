"""LDFY direct orders for ECBed (indexed) and OKIN receivers."""

from typing import Final

from .yzm_p1 import Levels

STOP: Final = bytes.fromhex("07064F01010101")
INDEXED_STOP: Final = bytes.fromhex("01010000000000")
PRESET_CODES: Final = {
    "gold": 0, "leg_relax": 1, "relax": 2, "reading": 3, "get_up": 4, "flat": 5,
}
PRESET_BASE: Final = {"all": 32, "left": 40, "right": 48}
MOTORS: Final = (3, 7, 11)


def indexed(index: int, order: bytes) -> bytes:
    # The app serializes 256 as the three hex digits "100", padded on the left.
    return index.to_bytes(2 if index == 256 else 1, "big") + order


def advance(index: int) -> int:
    return index + 1 if index <= 255 else 1


def position(axis: int, level: int) -> bytes:
    return bytes((1, MOTORS[axis], 1)) + (55 * level).to_bytes(2, "little") + bytes(2)


def preset(name: str, scope: str) -> bytes:
    if name == "flat" and scope == "all":
        return bytes.fromhex("01110100000000")
    if name == "anti_snore":
        return bytes.fromhex("01010300000000")
    if name == "tv" and scope == "all":
        return bytes.fromhex("01020300000000")
    code = PRESET_CODES["reading" if name == "tv" else name]
    return bytes((1, PRESET_BASE[scope] + code, 3)) + bytes(4)


def lift(levels: Levels) -> bytes:
    return b"\x09\x08\x18" + bytes(levels) + b"\x14\x14"


def firmness(levels: Levels) -> bytes:
    return b"\x07\x06\x17" + bytes(levels)


def snore_level(level: int) -> bytes:
    return bytes((0xAA, 8, 0xD3, level)) + bytes(6)
