"""Pressure feedback and the app's selection, independent of GATT delivery."""

from __future__ import annotations

from dataclasses import dataclass, field

from ...codec.smart_air_bed import Status
from ...codec.smart_zone_bed import Channel
from ...profiles.smart_air_bed import Layout


@dataclass(slots=True)
class Feedback:
    layout: Layout
    side: int = 0
    zone: int = 0
    pressures: list[int] = field(default_factory=list)
    memory: list[int] = field(default_factory=list)
    working: tuple[int, ...] = ()
    flags: int = 0
    turn: int = 0
    target: int | None = None
    start: int = 0
    adjusting: bool = False

    @property
    def channel(self) -> Channel:
        return self.layout.channels[self.side][self.zone]

    @property
    def actual(self) -> int | None:
        return self.pressures[self.channel] if self.channel < len(self.pressures) else None

    @property
    def working_sides(self) -> tuple[int, ...]:
        return tuple(dict.fromkeys(ch // self.layout.stride for ch in self.working))

    @property
    def active(self) -> bool:
        return bool(self.working and self.flags & 0x0B)

    @property
    def activity(self) -> str | None:
        if not self.pressures:
            return None
        if not self.active:
            return "idle"
        if self.flags & 1:
            return "inflating"
        if self.flags & 2:
            return "deflating"
        return "adjusting"

    def merge(self, status: Status) -> None:
        count = 2 if status.rotating else len(status.pressures)
        merging = count <= len(self.pressures)
        if not merging:
            self.pressures = [0] * count
            self.memory = [0] * count
        start = self.turn if status.rotating else 0
        end = start + len(status.pressures)
        self.pressures[start:end] = status.pressures
        self.memory[start:end] = status.memory
        if status.rotating:
            self.turn = 1 - self.turn
        self.flags = status.flags
        self.working = tuple(ch for ch in range(len(self.pressures)) if status.mask & (1 << ch))
        if self.adjusting:
            return
        if merging and self.target is not None:
            actual = self.actual or 0
            if (
                actual >= self.target - 1
                if self.target >= self.start
                else actual <= self.target + 1
            ):
                self.target = None
        if self.flags & 8 and self.working_sides[:1] == (self.side,):
            for index, channel in enumerate(self.layout.channels[self.side]):
                if channel in self.working:
                    if self.zone != index:
                        self.zone = index
                        self.target = None
                    break
