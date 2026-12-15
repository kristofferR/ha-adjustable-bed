"""The active bed's operation list and feedback-driven STOP decisions."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ...codec import bryte as wire
from ...codec.bryte import Operation, Side


@dataclass(frozen=True, slots=True)
class Playback:
    """Timeline identity, independent of the activity list."""

    identifier: int
    side: Side
    content: str | None
    device: str | None

    def matches(self, row: Operation) -> bool:
        # Reports can omit either string. A conflicting value identifies a
        # different timeline even when the receiver has reused its numeric ID.
        return (
            row.identifier == self.identifier
            and row.side in (self.side, Side.BOTH)
            and (not row.content or not self.content or row.content == self.content)
            and (not row.device or not self.device or row.device == self.device)
        )


class Operations:
    def __init__(self) -> None:
        self.active: dict[tuple[int, int], Operation] = {}
        self.playback: dict[Side, Playback] = {}
        self.marked: set[tuple[int, int]] = set()

    def clear(self) -> None:
        self.active.clear()
        self.marked.clear()
        self.playback.clear()

    def accepts(self, row: Operation) -> bool:
        return row.code != wire.TIMELINE or all(
            player.identifier != row.identifier or player.matches(row)
            for player in self.playback.values()
        )

    def update(self, reports: list[Operation]) -> list[Operation]:
        """An empty refresh is not a replacement list. Only terminal rows remove entries."""
        stops = []
        for op in reports:
            if op.state in (wire.STARTING, wire.RUNNING):
                previous = self.active.get(op.key)
                if previous and previous.state == wire.STOPPING:
                    continue
                if op.key in self.marked:
                    self.marked.remove(op.key)
                    stops.append(op)
                    op = replace(op, state=wire.STOPPING)
                self.active[op.key] = op
            elif op.state in (wire.STOPPING, wire.ENDED):
                self.active.pop(op.key, None)
                self.marked.discard(op.key)
                if op.code == wire.TIMELINE:
                    self.retire_player(op.identifier)
        return stops

    def first(self, side: Side, *codes: int) -> Operation | None:
        for code in codes:
            for op in self.active.values():
                if op.code == code and op.side in (side, Side.BOTH):
                    return op
        return None

    def motion(self, side: Side, *, wake_only: bool = False) -> Operation | None:
        if wake_only:
            return self.first(side, wire.WAVE, wire.WAKE)
        motion = self.first(side, wire.WAVE, wire.TIMELINE, wire.WAKE)
        # A stopped timeline can linger until its final report. The new
        # timeline's reported duration and remaining time take precedence.
        if motion and motion.code == wire.TIMELINE and motion.state == wire.STOPPING:
            if isinstance(current := self.player(side), Operation):
                return current
        return motion

    def retire_player(self, identifier: int) -> None:
        # Keep the operation for feedback until the terminal report. A STOP
        # acknowledgement already rules it out for replay and another STOP.
        key = identifier, wire.TIMELINE
        if op := self.active.get(key):
            self.active[key] = replace(op, state=wire.STOPPING)
        for side, playback in tuple(self.playback.items()):
            if playback.identifier == identifier:
                del self.playback[side]

    def acknowledge_player(self, playback: Playback, early: Operation | None) -> None:
        key = playback.identifier, wire.TIMELINE
        # The ACK resolves which of the pre-ACK reports belonged to this start.
        self.active.pop(key, None)
        self.retire_player(playback.identifier)
        if early and early.state in (wire.STOPPING, wire.ENDED):
            return
        if early and early.state in (wire.STARTING, wire.RUNNING):
            self.active[key] = early
        self.playback.pop(playback.side, None)
        self.playback[playback.side] = playback

    def player(self, side: Side, device: str | None = None) -> Operation | Playback | None:
        # The old operation can remain in the active list until its terminal
        # report. Follow the new acknowledgement even before it has a report.
        for row in reversed(self.playback.values()):
            if row.side in (side, Side.BOTH) and (device is None or row.device == device):
                key = row.identifier, wire.TIMELINE
                active = self.active.get(key)
                if key not in self.marked and (not active or active.state != wire.STOPPING):
                    return active or row
        return next(
            (
                op
                for op in self.active.values()
                if op.code == wire.TIMELINE
                and op.state != wire.STOPPING
                and op.side in (side, Side.BOTH)
                and op.key not in self.marked
                and (device is None or op.device == device)
            ),
            None,
        )

    def stop(self, selected: Operation) -> wire.Request | None:
        op = next(row for row in self.active.values() if row.identifier == selected.identifier)
        if op.state == wire.STARTING:
            self.marked.add(op.key)
            return None
        if op.state != wire.RUNNING:
            raise ValueError
        return wire.stop(op.identifier, op.code)
