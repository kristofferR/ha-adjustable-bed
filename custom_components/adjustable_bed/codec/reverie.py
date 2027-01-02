"""Reverie Protocol 108 XOR commands, Remote's unchecked light fields and Protocol 110 slots."""

from collections.abc import Iterable
from math import exp
from typing import Final

from .personal_comfort import xor

PREFIX: Final = 0x55
LIGHT_BRIGHTNESS: Final = 0x5A
LIGHT_TIMEOUT: Final = 0x5F
MAX_LIGHT_TIMEOUT: Final = 0xFFFF
MAX_LIGHT_PROGRESS: Final = 10

# Protocol 110: the write to the alarm characteristic that clears every stored alarm.
CLEAR_ALARMS: Final = b"\x02"
_STORE: Final = 0x80


def frame(payload: Iterable[int]) -> bytes:
    """Encode the payload between the Protocol 108 prefix and XOR byte."""
    body = bytes(payload)
    return xor(body[0], body[1:]) if body else xor(None)


def nightlight_brightness(progress: int) -> bytes:
    """Encode the app's nonlinear brightness setting as an unsigned word."""
    value = int(exp(10.373459 * (0.47 * (progress / MAX_LIGHT_PROGRESS) + 0.53)))
    return bytes((PREFIX, LIGHT_BRIGHTNESS)) + value.to_bytes(2, "big")


def nightlight_timeout(seconds: int) -> bytes:
    """Encode a saturated timeout, including zero for Off."""
    return bytes((PREFIX, LIGHT_TIMEOUT)) + min(seconds, MAX_LIGHT_TIMEOUT).to_bytes(2, "big")


def _hms(seconds: int) -> tuple[int, int, int]:
    return seconds // 3600, seconds // 60 % 60, seconds % 60


def stored_alarm(
    seconds: int,
    positions: tuple[int, int],
    massage: tuple[int, int],
    delays: tuple[int, int, int],
) -> tuple[bytes, ...]:
    """Encode one Protocol 108 alarm: head, foot, head massage and foot massage.

    ``seconds`` is the time left. Each later frame's own delay is added to its
    seconds byte, which never carries into the minutes.
    """
    hours, minutes, rest = _hms(seconds)
    return tuple(
        frame((0x80, 0x01, group, zone, value, hours, minutes, rest + delay, 0x00))
        for group, zone, value, delay in (
            (0x01, 0x01, positions[0], 0),
            (0x01, 0x00, positions[1], delays[0]),
            (0x02, 0x01, massage[0], delays[1]),
            (0x02, 0x00, massage[1], delays[2]),
        )
    )


def setting(
    head: int, foot: int, third: int, head_massage: int, foot_massage: int,
    *, slot: int | None = None, seconds: int = 0,
) -> bytes:
    """Encode Protocol 110's comfort setting: moved to now, or stored in ``slot``."""
    return bytes((
        0 if slot is None else _STORE + slot,
        head, foot, third, head_massage, foot_massage, *_hms(seconds), 0,
    ))


def arm_alarm(slot: int, seconds: int) -> bytes:
    """Arm the Protocol 110 alarm stored in ``slot``."""
    return bytes((0x01, 0x03, slot, 0x00, *_hms(seconds), 0x00))


def control_byte(value: int) -> bytes:
    """Encode one Protocol 110 control value for the selected characteristic."""
    return bytes((value,))


def percent(value: int) -> bytes:
    """110 position or brightness setter, clamped before conversion to a byte."""
    return control_byte(max(0, min(100, value)))


def variant(setting: int | None = None) -> bytes:
    """Read a 110 layout, or choose Default or Pillow Tilt. Dual Tilt is read-only."""
    if setting is None:
        return b"\x00\x0a"
    if setting not in (0, 1):
        raise ValueError("Unknown layout")
    return bytes((1, 10, setting, 0))
