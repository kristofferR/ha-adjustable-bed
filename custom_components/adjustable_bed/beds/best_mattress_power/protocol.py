"""Best Mattress settings carried by the shared Richmat record format."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import time

from ...codec.richmat import frame, record_20_len


def week_mask(days: Iterable[int], enabled: bool) -> int:
    return sum(1 << (7 - day) for day in set(days)) | int(enabled)


def repeat_alarm(slot: int, hour: int, minute: int, action: int, mask: int) -> bytes:
    return record_20_len(5, 1, 1, (slot, 0, hour, minute, action, mask))


def blanket_delay(enabled: bool, minutes: int) -> bytes:
    return record_20_len(13, 2, 1, (0, int(enabled), *(60 * minutes).to_bytes(2, "big")))


@dataclass(frozen=True, slots=True)
class BlanketSchedule:
    zone: int
    enabled: bool
    cool: bool
    start: time
    end: time
    repeat: int
    keep: bool
    delay_minutes: int
    temperatures: tuple[int, int, int, int]
    automatic: bool

    @property
    def limits(self) -> tuple[int, int]:
        return (16, 25) if self.cool else (25, 40)

    def frame(self) -> bytes:
        return record_20_len(
            13,
            7,
            1,
            (
                self.zone,
                int(self.enabled),
                self.start.hour,
                self.start.minute,
                self.end.hour,
                self.end.minute,
                self.repeat,
                int(self.keep),
                self.delay_minutes,
                *self.temperatures,
                int(self.automatic),
            ),
        )

    @classmethod
    def reported(cls, data: bytes) -> BlanketSchedule | None:
        if len(data) < 15 or data[0] not in (1, 2):
            return None
        try:
            start = time(data[3], data[4])
            end = time(data[5], data[6])
        except ValueError:
            return None
        cool = data[2] == 1
        low, high = (16, 25) if cool else (25, 40)
        return cls(
            data[0],
            data[1] == 1,
            cool,
            start,
            end,
            data[7],
            data[8] == 1,
            data[9],
            (
                min(high, max(low, data[10])),
                min(high, max(low, data[11])),
                min(high, max(low, data[12])),
                min(high, max(low, data[13])),
            ),
            data[14] != 0,
        )

    @classmethod
    def defaults(cls, zone: int, enabled: bool, cool: bool) -> BlanketSchedule:
        return cls(
            zone,
            enabled,
            cool,
            time(23),
            time(7),
            0xF9,
            True,
            5,
            (20, 21, 23, 22) if cool else (38, 36, 35, 37),
            False,
        )


def sound(group: int, source: int, mode: int = 0) -> bytes:
    if group == 6:
        return record_20_len(9, 6, 1, (0, 1, mode) if source == 2 else (0, 0))
    return record_20_len(9, 4, 1, (0, source, mode) if source in (2, 3) else (0, source))


def massage_gears(head: int, foot: int) -> bytes:
    """Version-one Best Mattress uses the 0x50 selector and two three-bit gears."""
    return frame(0x6E, 0x88, 0x50, (foot << 3) | head)
