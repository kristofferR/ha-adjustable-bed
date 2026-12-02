"""Emons Motion Bed P1 frames."""

from typing import Final

from .keeson import checked

SERVICE_UUID: Final = "518effe5-7e41-9710-0214-00adf8a7e5e8"
WRITE_UUID: Final = "518effe9-7e41-9710-0214-00adf8a7e5e8"

RELEASE: Final = 0x0E
CANCEL_PRESET: Final = 0x83
RECALL: Final = {"flat": 0x53, "zero_g": 0x49, "anti_snore": 0xCE, "a": 0x23, "b": 0x75}
SAVE: Final = {"zero_g": 0xFF, "anti_snore": 0xAF, "a": 0x42, "b": 0x2A}
MOTION: Final = {
    "back_up": 0xDB, "back_down": 0x2C,
    "legs_up": 0x54, "legs_down": 0x44,
    "third_up": 0x20, "third_down": 0xAB,
}

_PREFIX: Final = b"\x1d\x5c"
_WEEKDAYS: Final = (0x40, 0x20, 0x10, 0x08, 0x04, 0x02, 0x01)


def command(code: int) -> bytes:
    """Encode a single type-55 action."""
    return checked(_PREFIX + bytes((0x55, 0, 0, 0, code)))


def _time_frame(kind: int, mask: int, flags: int, seconds: int) -> bytes:
    return checked(_PREFIX + bytes((kind, mask, flags)) + seconds.to_bytes(2, "big"))


def _half_day(seconds: int) -> tuple[int, int]:
    return (1, seconds - 43_200) if seconds > 43_200 else (0, seconds)


def clock(day: int, seconds: int) -> bytes:
    """Encode a clock sample with the app's Sunday-zero weekday."""
    pm, seconds = _half_day(seconds)
    return _time_frame(0xA7, _WEEKDAYS[day - 1], pm, seconds)


def alarm(
    enabled: bool, days: list[bool], mode: int, position: int, intensity: int, seconds: int,
) -> bytes:
    """Encode the app's alarm schedule and action."""
    pm, seconds = _half_day(seconds)
    mask = (0x80 if enabled else 0) | sum(
        bit for bit, active in zip(_WEEKDAYS, days, strict=True) if active
    )
    action = (1 + position, 5 + intensity, 3 + position)[mode]
    return _time_frame(0x8B, mask, (1 << action) | pm, seconds)


def sleep_timer(minutes: int) -> bytes:
    """Encode the actual duration selected by the app handler."""
    return _time_frame(0xDF, 0, 0, minutes * 60)
