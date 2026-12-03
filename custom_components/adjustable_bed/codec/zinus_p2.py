"""Fixed five-byte frames and timer replies from the Zinus智能 B800 controller."""

from __future__ import annotations

from typing import Final

COMMANDS: Final = {
    "back_up": bytes.fromhex("01 00 00 00 40"),
    "back_down": bytes.fromhex("01 00 00 00 80"),
    "legs_up": bytes.fromhex("01 00 00 00 04"),
    "legs_down": bytes.fromhex("01 00 00 00 08"),
    "head_up": bytes.fromhex("01 00 00 00 01"),
    "head_down": bytes.fromhex("01 00 00 00 02"),
    "feet_up": bytes.fromhex("01 00 00 00 10"),
    "feet_down": bytes.fromhex("01 00 00 00 20"),
    "stop": bytes.fromhex("01 00 00 00 00"),
    "flat": bytes.fromhex("01 00 00 10 00"),
    "light_toggle": bytes.fromhex("01 00 04 00 00"),
    "massage_timer": bytes.fromhex("04 00 02 00 00"),
    "foot_massage": bytes.fromhex("01 00 00 02 00"),
    "massage_mode": bytes.fromhex("01 00 00 04 00"),
    "head_massage": bytes.fromhex("01 00 00 01 00"),
    "memory_1": bytes.fromhex("01 00 00 20 00"),
    "save_memory_1": bytes.fromhex("01 00 00 80 00"),
    "memory_2": bytes.fromhex("01 00 00 40 00"),
    "save_memory_2": bytes.fromhex("01 00 01 00 00"),
    "zero_g": bytes.fromhex("01 00 00 08 00"),
    "save_zero_g": bytes.fromhex("01 00 20 00 00"),
}

TIMER_REPLIES: Final = {
    b"\x05\x00": "10", b"\x10\x00": "10",
    b"\x05\x01": "20", b"\x10\x01": "20",
    b"\x05\x02": "30", b"\x10\x02": "30",
}


def timer_indicator(data: bytes) -> str | None:
    """Interpret a whole notification as one of the app's three timer labels."""
    return TIMER_REPLIES.get(data)
