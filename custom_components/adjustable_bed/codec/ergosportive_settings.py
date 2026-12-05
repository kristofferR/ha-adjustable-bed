"""ErgoSportive alarm, sleep settings and self-diagnosis records."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from . import sleep_assist_pro, sleep_assistant

DIAGNOSIS: Final = bytes.fromhex("AA0100080020000000805655")
ANTI_SNORE_ANGLE_QUERY: Final = bytes.fromhex("AA0100040006F455")

# Lift times for 5 to 30 degrees, in one-degree increments.
LIFT_TIMES: Final = {
    "single": (22, 25, 28, 30, 33, 37, 40, 43, 47, 50, 54, 57, 61,
               65, 69, 73, 77, 80, 84, 88, 92, 96, 100, 104, 108, 112),
    "double": (20, 23, 26, 29, 33, 36, 39, 43, 47, 51, 55, 59, 63,
               67, 71, 75, 79, 83, 87, 91, 95, 99, 103, 107, 111, 115),
}

STORAGE_SPLIT: Final = (
    {"left": (0, 2), "right": (0, 3)},
    {"left": (3, 1), "right": (2, 1)},
    {"left": (0, None), "right": (None, 1)},
    {"left": (None, 1), "right": (0, None)},
)


def alarm(
    slot: int, hour: int, minute: int, position: str, weekdays: int, *,
    extended: bool, light: int = 0, duration: int = 0,
) -> bytes:
    if extended:
        code = {"zero_g": 0x10, "massage": 0x03, "flat": 0x80, "backrest": 0x90, "none": 0xA0}
        return sleep_assist_pro.extended_alarm(slot, hour, minute, code[position], weekdays, light, duration)
    code = {"zero_g": "0", "massage": "1", "flat": "2"}
    return sleep_assistant.alarm(slot, hour, minute, code[position], weekdays, True)


def clear_alarm(slot: int, *, extended: bool) -> bytes:
    return sleep_assist_pro.clear_extended_alarm(slot) if extended else sleep_assistant.clear_alarm(slot)


def storage_argument(enabled: bool, side: str, split_type: int | None) -> int | None:
    if side == "both":
        return int(enabled)
    if split_type is None:
        return None
    return STORAGE_SPLIT[split_type][side][int(enabled)]


def storage(argument: int) -> bytes:
    return sleep_assistant.ascii_frame(f"600473653D{argument:02X}")


def sensitivity(level: int, intensity: int, samples: int, period: int, movement: int) -> bytes:
    """Keep the app's unpadded ASCII checksum on the direct BLE write."""
    frame = sleep_assistant.anti_snore(level, intensity, samples, period, movement)
    checksum = 114 - level - intensity - samples - period - movement if level else 114
    check = f"{checksum & 0xFFFFFFFF:X}".encode("ascii")
    if len(check) != 2:
        # Android parses the rest of the ASCII hex string as an int. An empty
        # string or a value too large for that int is written as a NUL.
        return frame[:-2] + check[:1] + b"\0"
    return frame


def angle(frame: bytes, layout: str) -> int | None:
    if len(frame) < 6 or frame[2:4] != b"\x06\x87":
        return None
    value = frame[4] + frame[5]
    times = LIFT_TIMES[layout]
    return times.index(value) + 5 if value in times else None


@dataclass(frozen=True, slots=True)
class Diagnosis:
    head_motor: bool
    foot_motor: bool
    head_massage: bool
    foot_massage: bool


def diagnosis(frame: bytes) -> Diagnosis | None:
    if not (
        len(frame) == 20 and frame[2:4] == b"\x0d\x91"
        or len(frame) == 21 and frame[2:4] == b"\x0e\x91"
    ):
        return None
    flags = frame[4]
    if flags >> 6 != 3:
        return None
    return Diagnosis(flags & 3 == 3, flags & 12 == 12, not flags & 16, not flags & 32)
