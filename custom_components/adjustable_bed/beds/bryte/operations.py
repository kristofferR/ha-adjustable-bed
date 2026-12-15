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

    @property
    def key(self) -> tuple[int, int]:
        return self.identifier, wire.TIMELINE

    def matches(self, row: Operation) -> bool:
        # Reports can omit either string. A conflicting value identifies a
        # different timeline even when the receiver has reused its numeric ID.
        return (
            row.identifier == self.identifier
            and row.side in (self.side, Side.BOTH)
            and (not row.content or not self.content or row.content == self.content)
            and (not row.device or not self.device or row.device == self.device)
        )


@dataclass(slots=True, eq=False)
class Activity:
    """One continuous operation, even if a later report fills in missing fields."""

    row: Operation
    start: Playback | None = None

    def matches(self, row: Operation) -> bool:
        old = self.row
        return old.side == row.side and (
            old.code != wire.TIMELINE
            or Playback(old.identifier, old.side, old.content, old.device).matches(row)
        )


type StopTarget = Activity | Playback


class Operations:
    def __init__(self) -> None:
        self.active: dict[tuple[int, int], Activity] = {}
        self.playback: dict[Side, Playback] = {}
        self.marked: set[tuple[int, int]] = set()

    def clear(self) -> None:
        self.active.clear()
        self.marked.clear()
        self.playback.clear()

    def update(self, reports: list[Operation]) -> list[Activity]:
        """Track each report in order, including ID reuse in the same packet."""
        stops = []
        for op in reports:
            activity = self.active.get(op.key)
            player = next((p for p in self.playback.values() if p.key == op.key), None)
            if op.state in (wire.STARTING, wire.RUNNING):
                if player and not player.matches(op):
                    # An active replacement supersedes even a local start ACK.
                    del self.playback[player.side]
                    player = None
                    activity = None
                if activity is None or not activity.matches(op):
                    self.marked.discard(op.key)
                    self.active[op.key] = Activity(op, player)
                    continue
                previous = activity.row
                if op.code == wire.TIMELINE:
                    op = replace(
                        op,
                        content=op.content or previous.content,
                        device=op.device or previous.device,
                    )
                if op.key in self.marked:
                    self.marked.remove(op.key)
                    stops.append(activity)
                    op = replace(op, state=wire.STOPPING)
                elif previous.state == wire.STOPPING:
                    # Retain new identity information while the STOP is queued.
                    op = replace(op, state=wire.STOPPING)
                activity.row = op
            elif op.state in (wire.STOPPING, wire.ENDED):
                # A single-side start may report motion on BOTH and completion
                # on the requested side. Both reports must agree with its ACK.
                start = activity.start if activity else player
                if start:
                    if not start.matches(op):
                        continue
                elif activity and not activity.matches(op):
                    continue
                self.active.pop(op.key, None)
                self.marked.discard(op.key)
                if op.code == wire.TIMELINE:
                    self.retire_player(op.identifier)
        return stops

    def first(self, side: Side, *codes: int) -> Operation | None:
        for code in codes:
            for activity in self.active.values():
                op = activity.row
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
        if activity := self.active.get(key):
            activity.row = replace(activity.row, state=wire.STOPPING)
        for side, playback in tuple(self.playback.items()):
            if playback.identifier == identifier:
                del self.playback[side]

    def acknowledge_player(self, playback: Playback, early: Operation | None) -> None:
        key = playback.key
        # The ACK resolves which of the pre-ACK reports belonged to this start.
        self.active.pop(key, None)
        self.marked.discard(key)
        self.retire_player(playback.identifier)
        if early and early.state in (wire.STOPPING, wire.ENDED):
            return
        if early and early.state in (wire.STARTING, wire.RUNNING):
            self.active[key] = Activity(early, playback)
        self.playback.pop(playback.side, None)
        self.playback[playback.side] = playback

    def player(self, side: Side, device: str | None = None) -> Operation | Playback | None:
        # The old operation can remain in the active list until its terminal
        # report. Follow the new acknowledgement even before it has a report.
        for row in reversed(self.playback.values()):
            if row.side in (side, Side.BOTH) and (device is None or row.device == device):
                key = row.key
                active = self.active.get(key)
                if key not in self.marked and (not active or active.row.state != wire.STOPPING):
                    return active.row if active else row
        return next(
            (
                op
                for activity in self.active.values()
                if (op := activity.row).code == wire.TIMELINE
                and op.state != wire.STOPPING
                and op.side in (side, Side.BOTH)
                and op.key not in self.marked
                and (device is None or op.device == device)
            ),
            None,
        )

    def retire_surface(self, side: Side) -> None:
        """Only a whole-bed STOP includes operations addressed to BOTH."""
        for key, activity in tuple(self.active.items()):
            op = activity.row
            if op.code in (wire.WAVE, wire.WAKE, wire.TIMELINE) and (
                side == Side.BOTH or op.side == side
            ):
                del self.active[key]
                self.marked.discard(key)
                if op.code == wire.TIMELINE:
                    self.retire_player(op.identifier)
        for target in Side if side == Side.BOTH else (side,):
            self.playback.pop(target, None)

    def current(self, selected: StopTarget) -> bool:
        """A terminal report or a conflicting identity ends the selected operation."""
        if isinstance(selected, Activity):
            return (
                self.active.get(selected.row.key) is selected
                and selected.row.state != wire.STOPPING
            )
        activity = self.active.get(selected.key)
        return self.playback.get(selected.side) is selected and (
            activity is None
            or activity.row.state != wire.STOPPING
            and selected.matches(activity.row)
        )

    def should_stop(self, selected: StopTarget) -> bool:
        if not self.current(selected):
            return False
        activity = selected if isinstance(selected, Activity) else self.active.get(selected.key)
        if activity and activity.row.state == wire.STARTING:
            self.marked.add(activity.row.key)
            return False
        return True
