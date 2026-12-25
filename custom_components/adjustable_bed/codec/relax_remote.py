"""Serials, the storage bed password and the reports of the RMT-Relax family.

Their frames are CheersSleep's P1 frames. GERBRSI and Enwo count their serials
like EasyCtrl, so they use that app's counters.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from .cheerssleep import p1

CONTROL: Final = 1
SET_PARAMETER: Final = 3
PASSWORD_ENTER: Final = 0xF000
PASSWORD_CHANGE: Final = 0xF002
_REPLY: Final = 0x81
_REPLIES: Final = {0xF003: True, 0xF004: False}
_RATES: Final = 0xF00A
_SLEEP_MODULE: Final = 0xF00B
_CLIMATE: Final = 0xF00C
type Side = Literal["left", "right"]
_SIDES: Final[dict[int, Side]] = {1: "left", 2: "right"}


@dataclass(slots=True)
class Counters:
    """The app's serials: one for commands, one for settings, both starting at 1.

    A tap takes the serial and then counts. A held command counts first, and
    only when its code differs from the last held one, so repeats share a serial.
    """

    command: int = 1
    held: int = 0
    settings: int = 1

    def control(self, code: int, parameter: int = 0, *, cached: bool = False) -> bytes:
        if cached:
            if code != self.held:
                self.command += 1
            self.held = code
            return p1(self.command, CONTROL, code, parameter)
        return self._tap(CONTROL, code, parameter)

    def forget_held(self) -> None:
        """Count the next held command, also when its code is the last one's."""
        self.held = 0

    def password(self, code: int, value: int) -> bytes:
        return self._tap(SET_PARAMETER, code, value)

    def setting(self, code: int, value: int) -> bytes:
        frame = p1(self.settings, SET_PARAMETER, code, value)
        self.settings += 1
        return frame

    def _tap(self, kind: int, code: int, parameter: int) -> bytes:
        frame = p1(self.command, kind, code, parameter)
        self.command += 1
        return frame


def password_value(password: str) -> int:
    """The number sent for a password of six digits, or for an empty one."""
    if password and not (len(password) == 6 and password.isascii() and password.isdecimal()):
        raise ValueError("The password has six digits")
    return int(password or 0) + (135790 if password.startswith("0") else 0)


def is_password(frame: bytes) -> bool:
    return (
        len(frame) == 8
        and frame[1] == SET_PARAMETER
        and int.from_bytes(frame[2:4], "little") in (PASSWORD_ENTER, PASSWORD_CHANGE)
    )


def password_reply(data: bytes) -> bool | None:
    """Whether the bed accepted the password; None for any other notification."""
    code = _reply(data)
    return None if code is None else _REPLIES.get(code)


def private_notification(data: bytes) -> bool:
    """Whether a notification holds a sleeper's rates or the sleep module's identity."""
    return _reply(data) in (_RATES, _SLEEP_MODULE)


def sleep_rates(data: bytes) -> tuple[Side, int, int] | None:
    """The side, heart rate and breathing rate of a sleeper."""
    if _reply(data) != _RATES or len(data) < 7 or data[4] not in _SIDES:
        return None
    return _SIDES[data[4]], data[5], data[6]


def climate(data: bytes) -> tuple[float, int] | None:
    """The temperature in °C and the humidity in percent."""
    if _reply(data) != _CLIMATE or len(data) < 7:
        return None
    return int.from_bytes(data[4:6], "little") / 10, data[6]


def _reply(data: bytes) -> int | None:
    return int.from_bytes(data[2:4], "little") if len(data) >= 4 and data[1] == _REPLY else None
