"""Serials and the storage bed password of RMT-Relax and CHEERS Z series.

Their frames are CheersSleep's P1 frames. GERBRSI counts its serials like
EasyCtrl, so it uses that app's counters.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .cheerssleep import p1

CONTROL: Final = 1
SET_PARAMETER: Final = 3
PASSWORD_ENTER: Final = 0xF000
PASSWORD_CHANGE: Final = 0xF002
_REPLY: Final = 0x81
_REPLIES: Final = {0xF003: True, 0xF004: False}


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
    if len(data) < 4 or data[1] != _REPLY:
        return None
    return _REPLIES.get(int.from_bytes(data[2:4], "little"))
