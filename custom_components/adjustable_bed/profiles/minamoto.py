"""Minamoto Bed 1.1.4 position words and manager query frames."""

from typing import Final

from ..codec import keeson, okin_nframe

CONTROL_WORDS: Final = {
    "stop": 0,
    "head_up": 1,
    "head_down": 2,
    "foot_up": 4,
    "foot_down": 8,
    "flat": 0x08000000,
    "tv": 0x4000,
    "anti_snore": 0x8000,
    "zero_g": 0x1000,
    "memory_1": 0x10000,
}
MEMORY_2: Final = {"p1": 0x40000, "p2": 0x2000}
RELEASE_OFFSETS: Final = (0.1, 0.4)
QUERY_GAP: Final = 0.3


def control_frame(route: str, action: str) -> bytes:
    """Encode one explicit route's position command."""
    word = MEMORY_2[route] if action == "memory_2" else CONTROL_WORDS[action]
    if route == "p1":
        return keeson.frame(word, header=0xE6, side=0)
    return okin_nframe.frame40(word)


def query_frames(route: str) -> tuple[bytes, ...]:
    """Return the alarm list's single manager query."""
    if route == "p1":
        return (keeson.checked(bytes.fromhex("e18003")),)
    return (okin_nframe.request(0xC0), okin_nframe.request(0xD0))
