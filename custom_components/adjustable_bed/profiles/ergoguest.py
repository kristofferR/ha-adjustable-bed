"""ErgoGuest A142 remote keys and verified notification fields."""

from typing import Final

from ..codec.sleep_assistant import aa_key

WORDS: Final = {
    "head_up": 0x1,
    "head_down": 0x2,
    "feet_up": 0x4,
    "feet_down": 0x8,
    "zero_g": 0x1000,
    "massage_timer": 0x200,
    "massage_all": 0x100,
    "massage_head_up": 0x800,
    "massage_head_down": 0x800000,
    "massage_foot_up": 0x400,
    "massage_foot_down": 0x1000000,
    "massage_header": 0x800,
    "massage_footer": 0x400,
    "tv": 0x4000,
    "anti_snore": 0x8000,
    "light": 0x20000,
    "flat": 0x8000000,
    "inquiry": 0,
    "release": 0,
}
MOTORS: Final = ("head_up", "head_down", "feet_up", "feet_down")
REFRESH_MS: Final = 100
MOTOR_RELEASE_MS: Final = 300
TOUCH_RELEASE_MS: Final = 500
INQUIRY_MS: Final = (300, 500, 700)


def frame(action: str) -> bytes:
    return aa_key(WORDS[action])


def remote_fields(data: bytes) -> tuple[int | None, bool | None]:
    """Return the projected timer indicator and the DD light reading."""
    if len(data) not in (19, 22):
        return None, None
    offset = 15 if len(data) == 19 else 16
    timer = {255: -1, 1: 0, 2: 1, 3: 2}.get(data[offset])
    light = 0x40 <= data[offset - 1] <= 0x7F if data[0] == 0xDD else None
    return timer, light
