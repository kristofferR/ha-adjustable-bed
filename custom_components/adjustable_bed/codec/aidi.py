"""AiDi fixed button records and little-endian angle frames."""

from typing import Final

_FIXED: Final = {
    "head_up": "ffffffff050000000116c0",
    "head_down": "ffffffff050000000256c1",
    "back_up": "ffffffff05000000039701",
    "back_down": "ffffffff0500000004d6c3",
    "legs_up": "ffffffff05000000065702",
    "legs_down": "ffffffff050000000796c2",
    "lumbar_up": "ffffffff050000000d16c5",
    "lumbar_down": "ffffffff050000000e56c4",
    "stop": "ffffffff0500000000d700",
    "flat": "ffffffff0500000008d6c6",
    "movie": "ffffffff05000000051703",
    "zero_g": "ffffffff05000000091706",
    "anti_snore": "ffffffff050000000f9704",
    "sleep_aid": "ffffffff050005006a472e",
    "yoga": "ffffffff050000004e5734",
    "save_1": "ffffffff050000a00a2f07",
    "memory_1": "ffffffff050000a10a2e97",
    "save_2": "ffffffff050000b00be307",
    "memory_2": "ffffffff050000b10be297",
    "heartbeat": "ffffffff03002800039f09",
}
ANGLE_HEADER: Final = bytes.fromhex("ffffffff0100")


def fixed(key: str) -> bytes:
    """Reproduce a signed literal without deriving checksums for fixed keys."""
    return bytes.fromhex(_FIXED[key])


def angle_frame(opcode: int, data: bytes) -> bytes:
    frame = ANGLE_HEADER + bytes((opcode, 10 + len(data))) + data
    return frame + (sum(frame) & 0xFFFF).to_bytes(2, "little")


def target(axis: int, speed: int, value: int) -> bytes:
    return angle_frame(0x16, bytes((speed, axis, value)) + bytes(7))


def query() -> bytes:
    return angle_frame(0x17, bytes((0xA0,)) + bytes(9))


def angles(data: bytes) -> tuple[int, int, int, int] | None:
    if len(data) < 20 or data[:8] != ANGLE_HEADER + b"\x18\x14":
        return None
    if int.from_bytes(data[18:20], "little") != sum(data[:18]) & 0xFFFF:
        return None
    return data[9], data[10], data[11], data[12]
