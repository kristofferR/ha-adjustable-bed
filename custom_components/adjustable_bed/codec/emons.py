"""Emons Motion Bed P1 frames."""

from datetime import datetime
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

# Model 0's vibration: off, the intensity and wave in the app's order, and
# the timer by its minutes.
MASSAGE_OFF: Final = 0xCB
MASSAGE_INTENSITY: Final = (0x1A, 0x65, 0xC1)
MASSAGE_WAVE: Final = (0x37, 0x73, 0x7C)
MASSAGE_TIMER: Final = {10: 0x91, 20: 0x30, 30: 0x88}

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


def massage_on(wave: int, intensity: int) -> tuple[bytes, ...]:
    """Start vibration at the app's current wave and intensity, on the 10 minute timer."""
    return massage_timer(10, wave, intensity)[1:]


def massage_wave(wave: int, intensity: int) -> tuple[bytes, ...]:
    """Choose a wave, then resend the current intensity."""
    return command(MASSAGE_WAVE[wave]), command(MASSAGE_INTENSITY[intensity])


def massage_timer(minutes: int, wave: int, intensity: int) -> tuple[bytes, ...]:
    """Restart vibration on a timer at the current wave and intensity."""
    codes = (MASSAGE_OFF, MASSAGE_TIMER[minutes], MASSAGE_INTENSITY[0])
    return (*map(command, codes), *massage_wave(wave, intensity))


def stop_alarm() -> tuple[bytes, ...]:
    """Stop a sounding alarm: cancel its movement, then its vibration."""
    return command(CANCEL_PRESET), command(MASSAGE_OFF)


def clock_at(now: datetime) -> bytes:
    """The clock frame for a local time, its weekday counted from Sunday zero."""
    return clock(now.isoweekday() % 7, now.hour * 3600 + now.minute * 60 + now.second)
