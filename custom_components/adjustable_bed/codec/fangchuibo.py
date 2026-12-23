"""纺锤波 (Fangchuibo) mattress: register frames in the shape of Modbus RTU.

``01 | function | payload | CRC-16/MODBUS, low byte first``. Function ``03``
reads registers, ``06`` writes one and ``10`` writes several.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntFlag
from typing import Final, Literal

from .ff_frame import with_crc

type Side = Literal["left", "right", "both"]

SERVICE: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000fff2-0000-1000-8000-00805f9b34fb"

_READ, _WRITE_ONE, _WRITE_MANY = 0x03, 0x06, 0x10
_REGISTERS: Final = 15
_MODE_REGISTER: Final = 0
_SIDE_REGISTER: Final = {"left": 9, "right": 10}
_STATE_HEAD: Final = bytes((1, _READ, _REGISTERS * 2))
STATE_LENGTH: Final = len(_STATE_HEAD) + _REGISTERS * 2 + 2
_POINT_KEY: Final = slice(13, 21)


class Mode(IntFlag):
    """The bits of register 0 the app reads."""

    SLEEP = 0x0001
    WAKE = 0x0002
    ONLINE = 0x1000
    POINT_KEY = 0x2000
    FIXED_SINGLE = 0x4000
    SINGLE = 0x8000


# What the app keeps of register 0 in every write. The rest is cleared, so a
# sleep or wake write drops the layout bit and a layout write drops the mode.
_KEPT: Final = 0x1110


def _frame(function: int, *words: int, count: int | None = None) -> bytes:
    data = [word.to_bytes(2, "big") for word in words]
    if count is not None:
        data.insert(2, bytes((count,)))
    return with_crc(bytes((1, function)) + b"".join(data))


READ_STATE: Final = _frame(_READ, 0, _REGISTERS)


def set_points(side: Side, left: int, right: int) -> bytes:
    """Write one side's set-point, or both in the single layout."""
    if side == "both":
        return _frame(_WRITE_MANY, _SIDE_REGISTER["left"], 2, left, right, count=4)
    return _frame(_WRITE_ONE, _SIDE_REGISTER[side], left if side == "left" else right)


def mode(current: int, selected: Mode) -> bytes:
    return _frame(_WRITE_ONE, _MODE_REGISTER, current & _KEPT | selected)


def layout(current: int, *, single: bool) -> bytes:
    return _frame(_WRITE_ONE, _MODE_REGISTER, current & _KEPT | (Mode.SINGLE if single else 0))


def acknowledgement(request: bytes) -> bytes:
    """One written register is echoed; several are answered with address and count."""
    return request if request[1] == _WRITE_ONE else with_crc(request[:6])


@dataclass(frozen=True, slots=True)
class State:
    mode: Mode
    hardware: int
    firmware: int
    left: int
    right: int
    left_current: int
    right_current: int

    @property
    def single(self) -> bool:
        return Mode.SINGLE in self.mode


def _is_state(data: bytes) -> bool:
    return len(data) == STATE_LENGTH and data.startswith(_STATE_HEAD)


def parse_state(data: bytes) -> State | None:
    """Read a complete state reply. The app checks only its length."""
    if not _is_state(data) or with_crc(data[:-2]) != data:
        return None

    def register(number: int) -> int:
        start = len(_STATE_HEAD) + number * 2
        return int.from_bytes(data[start : start + 2], "big")

    version = register(4)
    return State(
        Mode(register(_MODE_REGISTER)),
        version >> 8,
        version & 0xFF,
        *(register(number) for number in (9, 10, 12, 13)),
    )


def without_point_key(data: bytes) -> bytes:
    """Blank the mattress's own key, which nothing here uses, for logs and captures."""
    if not _is_state(data) or not data[3] & (Mode.POINT_KEY >> 8):
        return data
    return data[: _POINT_KEY.start] + b"*" * 8 + data[_POINT_KEY.stop :]
