"""Wire tables and layout for Adjustable bed (Lumbar)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from ..codec import okin_5a, okin_nframe

Table = Literal["25_42_02", "35_22_01", "36_33_04a"]

THREE_MOTOR_PREFIX: Final = "star254201"
RELEASE_STOP_OFFSETS_S: Final = (0.0, 0.1)
MASSAGE_TIMERS: Final = (10, 20, 30)
MASSAGE_STEP_KEYS: Final = (
    "head_massage_up",
    "head_massage_down",
    "foot_massage_up",
    "foot_massage_down",
)
VOICE_MOTORS: Final = {
    "voice_head_up": 0x00,
    "voice_head_down": 0x01,
    "voice_feet_up": 0x02,
    "voice_feet_down": 0x03,
    "voice_lumbar_up": 0x06,
    "voice_lumbar_down": 0x07,
}
STAR_KEYS: Final = {
    **{action: (0x40, key) for action, key in VOICE_MOTORS.items()},
    "memory_1": (0x30, 0x1A),
    "memory_2": (0x30, 0x1B),
    "save_memory_1": (0x30, 0x94),
    "save_memory_2": (0x30, 0x95),
    "reset_memories": (0x40, 0x37),
    "head_massage_up": (0x30, 0x60),
    "head_massage_down": (0x30, 0x61),
    "foot_massage_up": (0x30, 0x62),
    "foot_massage_down": (0x30, 0x63),
    "next_massage_mode": (0x30, 0x58),
    "light_on": (0x30, 0x73),
    "light_off": (0x30, 0x74),
    "light_up": (0x30, 0x80),
    "light_down": (0x30, 0x81),
    "white_light": (0x30, 0x89),
}
LONG_MEMORY_KEYS: Final = {
    "memory_1": 0x0001000000000000,
    "memory_2": 0x0004000000000000,
}
STATUS_QUERY: Final[dict[Table, bytes]] = {
    "25_42_02": bytes.fromhex("00 0b"),
    "35_22_01": okin_5a.WAKE,
    "36_33_04a": b"\x00",
}


def layout_frame(table: Table, action: str) -> bytes | None:
    """Encode keys specific to this delivery, if defined for the table."""
    if table == "35_22_01" and action in STAR_KEYS:
        page, key = STAR_KEYS[action]
        return okin_5a.command(key, page)
    if table == "25_42_02":
        if action in LONG_MEMORY_KEYS:
            return okin_nframe.frame(LONG_MEMORY_KEYS[action], 8)
        if action in MASSAGE_STEP_KEYS:
            # An empty per-zone body decodes to one zero byte on this app.
            return bytes.fromhex("08 02 00")
    return None


MEMORY_RECALL_FRAMES: Final = frozenset(
    frame
    for table in ("25_42_02", "35_22_01")
    for action in LONG_MEMORY_KEYS
    if (frame := layout_frame(table, action)) is not None
)


def massage_timer_frame(minutes: int) -> bytes:
    return okin_5a.extended(0x07, MASSAGE_TIMERS.index(minutes) + 1)


@dataclass(frozen=True, slots=True)
class MassageReport:
    time: int
    wave: int
    head: int
    foot: int
    light: int


def parse_massage_report(data: bytes) -> MassageReport | None:
    """Decode a P2 massage report with the table's zero defaults for short packets."""
    if len(data) < 3 or not data.startswith(b"\xa5\x0b"):
        return None

    def byte(index: int) -> int:
        return data[index] if index < len(data) else 0

    ticks = byte(4) * 256 + byte(5)
    strength = byte(7)
    return MassageReport(
        (ticks + 599) // 600, byte(6) & 15, strength & 15, strength >> 4, byte(15) >> 4
    )
