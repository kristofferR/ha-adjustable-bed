"""A5 replies report sides but have no request identifiers."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from ...codec import auto_pilot_2 as wire


@dataclass(slots=True)
class Waiter:
    side: int
    mode: int
    kind: int
    single: bool = False
    submitted: bool = False
    stop_side: int | None = None
    stop_sent: bool = False
    done: asyncio.Event = field(default_factory=asyncio.Event)
    completed: set[int] = field(default_factory=set)
    progress: int | None = None

    def receive(self, event: wire.Event) -> None:
        if event.progress is not None:
            self.progress = round(100 * event.progress)
        if not event.complete:
            return
        self.completed.update(sides(event.side))
        required = (wire.LEFT,) if self.single and self.kind != 1 else sides(self.side)
        if self.mode == 0 or self.completed.issuperset(required):
            self.done.set()


def sides(side: int) -> tuple[int, ...]:
    return (wire.LEFT, wire.RIGHT) if side == wire.BOTH else (side,)


class Events:
    def __init__(self) -> None:
        self.pending: dict[tuple[int, int], Waiter] = {}

    def register(self, waiter: Waiter) -> None:
        waiter.submitted = True
        for side in sides(waiter.side):
            self.pending[side, waiter.mode] = waiter

    def remove(self, waiter: Waiter) -> None:
        for key in tuple(self.pending):
            if self.pending[key] is waiter:
                del self.pending[key]

    def dispatch(self, frame: bytes) -> int | None:
        body = wire.serial_data(frame, 0xA5)
        # All registered commands are X1. Missing protocol leaves the filter open.
        if not self.pending or body is None or (body and body[0] != 1):
            return None
        side = body[2] if len(body) > 2 else wire.BOTH
        keys = [key for key in self.pending if side >= wire.BOTH or key[0] == side]
        progress = None
        for key in keys or [next(reversed(self.pending))]:
            waiter = self.pending[key]
            event = wire.event(body, waiter.mode, waiter.kind)
            waiter.receive(event)
            if waiter.mode == 8:
                progress = waiter.progress
            # Removing a callback and satisfying its outer wait are distinct.
            if event.complete:
                del self.pending[key]
        return progress
