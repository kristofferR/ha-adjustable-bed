"""AHB MyBed's text pump commands, pump reports and 16-byte base status.

The base's commands are ordinary Keeson E5 words; ``codec/keeson.py`` builds them.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntFlag
from struct import unpack_from
from typing import Final, Literal

type Side = Literal["left", "right"]
SIDES: Final[tuple[Side, Side]] = ("left", "right")
PUMP_SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
# Commands and reports share one characteristic.
PUMP_CHAR: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"

_LETTER: Final[dict[Side, str]] = {"left": "L", "right": "R"}
_REPORT_SIZE: Final = 18
# The first hex digit is present but the app never uses it. Capital digits are rejected.
_REPORT: Final = re.compile(rb"EX(\d{3})(\d{3})(\d{3})(\d{3})[0-9a-f]([0-9a-f]{3})")


def set_firmness(side: Side, target: int) -> bytes:
    if not 0 <= target <= 999:
        raise ValueError("A firmness target has three digits")
    return f"S{_LETTER[side]}b{target:03d}\n".encode("ascii")


def stop(side: Side) -> bytes:
    return f"S{_LETTER[side]}9\n".encode("ascii")


class PumpState(IntFlag):
    INFLATING = 0x001
    DEFLATING = 0x002
    CHECKING_PRESSURE = 0x004
    SETTING_MEMORY_PRESSURE = 0x008
    SELF_ADAPTING = 0x010
    RE_INFLATING = 0x040
    LEFT_ACTIVE = 0x100
    RIGHT_ACTIVE = 0x200


_SIDE_ACTIVE: Final[dict[Side, PumpState]] = {
    "left": PumpState.LEFT_ACTIVE,
    "right": PumpState.RIGHT_ACTIVE,
}


@dataclass(frozen=True, slots=True)
class PumpReport:
    pressure: dict[Side, int]
    memory: dict[Side, int]
    state: PumpState

    @property
    def running(self) -> bool:
        """Air is moving, on whichever side."""
        return bool(self.state & (PumpState.INFLATING | PumpState.DEFLATING))

    def adjusting(self, side: Side) -> bool:
        return self.running and bool(self.state & _SIDE_ACTIVE[side])


class PumpStream:
    """Find complete reports in notifications that may split or join them."""

    def __init__(self) -> None:
        self._pending = b""

    def feed(self, chunk: bytes) -> Iterator[PumpReport]:
        data = self._pending + chunk
        end = 0
        for match in _REPORT.finditer(data):
            end = match.end()
            left_memory, left, right_memory, right = (int(match[i]) for i in range(1, 5))
            yield PumpReport(
                {"left": left, "right": right},
                {"left": left_memory, "right": right_memory},
                PumpState(int(match[5], 16)),
            )
        self._pending = data[end:][1 - _REPORT_SIZE :]


@dataclass(frozen=True, slots=True)
class BaseStatus:
    """Positions and the running timer have no unit; the app never shows them."""

    head: int
    foot: int
    head_level: int
    foot_level: int
    timer: int
    flags: int
    timer_option: int

    @property
    def body_level(self) -> int:
        """The app's Off, Low, Medium and High, from the average of both zones."""
        average = (self.head_level + self.foot_level) // 2
        return 3 if average >= 6 else 2 if average >= 3 else 1 if average else 0


def parse_base_status(data: bytes) -> BaseStatus | None:
    """Only the length identifies a status. The app checks no header or checksum."""
    if len(data) != 16:
        return None
    head, foot, *rest, option = unpack_from("<HHBBiBB", data, 3)
    return BaseStatus(
        *(0 if count > 0x8FFF else count for count in (head, foot)),
        *rest,
        timer_option=0 if option == 0xFF else option,
    )
