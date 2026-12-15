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


# HEKA's level keys are literal records too. Frequency zero has no UI path.
_LEVELS: Final = {
    "back": ("4f96f4", "50d73c", "5116fc", "5256fd"),
    "legs": ("53973d", "54d6ff", "55173f", "56573e"),
    "frequency": ("", "58d6fa", "59173a", "5a573b"),
}


def massage_level(zone: str, level: int) -> bytes:
    if not 0 <= level <= 3 or not (suffix := _LEVELS[zone][level]):
        raise ValueError("Invalid massage level")
    return bytes.fromhex("ffffffff05000000" + suffix)


def massage(back: int, legs: int, frequency: int, timer: int) -> bytes:
    return angle_frame(0x1C, bytes((5, back, legs, frequency, timer & 255)) + bytes(5))


def heka_positions(data: bytes, offsets: dict[str, int]) -> dict[str, tuple[int, bool]]:
    """HEKA checks only the length and operation, and remaps the L5 waist."""
    if len(data) < 20 or data[6] != 0x18:
        return {}
    return {key: (data[i], data[i + 4] == 53) for key, i in offsets.items()}


def massage_stopped(data: bytes) -> bool:
    return len(data) >= 20 and data[6] == 0x1C and data[9:11] == bytes(2)
