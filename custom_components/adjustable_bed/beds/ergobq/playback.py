"""Link-local selection and countdown for ErgoBQ 1.9 programs."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace

from ...codec.ergobq import PlaybackReport


@dataclass(frozen=True, slots=True)
class ProgramSelection:
    mode: int
    program: bytes | None

    @property
    def saved(self) -> bool:
        return 11 <= self.mode <= 30


@dataclass(frozen=True, slots=True)
class PlaybackState:
    selection: ProgramSelection | None = None
    segment: int = -1
    remaining: int = 0
    total: int = 1
    reported_mode: int | None = None


@dataclass(slots=True)
class _PendingSelection:
    choice: ProgramSelection
    confirmed: bool = False
    previous: PlaybackState | None = None
    previous_active: ProgramSelection | None = None
    next_tick: float | None = None


class Playback:
    def __init__(self, publish: Callable[[PlaybackState], None]) -> None:
        self.state = PlaybackState()
        self.active_selection: ProgramSelection | None = None
        self.selection_epoch = 0
        self._publish = publish
        self._requested: ProgramSelection | None = None
        self._cached: ProgramSelection | None = None
        self._saved: dict[int, ProgramSelection] = {}
        self._timer: asyncio.TimerHandle | None = None
        self._pending: _PendingSelection | None = None

    def stage(self, selection: ProgramSelection) -> None:
        # A notification can arrive inside the final backend write. Use the
        # staged choice only for matching feedback until that write succeeds.
        self._pending = _PendingSelection(selection)

    def commit(self) -> None:
        pending, self._pending = self._pending, None
        if pending is None:
            return
        selection = pending.choice
        # An accepted start supersedes the old playback even before the bed
        # reports the new countdown. Keep displaying the last observed time.
        self.selection_epoch += 1
        self.active_selection = selection if pending.confirmed and self.state.remaining > 0 else None
        self._requested = selection
        if selection.saved:
            self._saved[selection.mode] = selection
        else:
            self._cached = selection

    def discard(self) -> None:
        pending, self._pending = self._pending, None
        if pending is None or pending.previous is None:
            return
        previous, next_tick = pending.previous, pending.next_tick
        now = asyncio.get_running_loop().time()
        if next_tick is not None and next_tick <= now:
            elapsed = int(now - next_tick) + 1
            previous = (
                replace(previous, remaining=previous.remaining - elapsed)
                if previous.remaining > elapsed else PlaybackState()
            )
            next_tick += elapsed
        self._set_active(pending.previous_active if previous.selection is not None else None)
        self._update(previous, next_tick=next_tick)

    def report(self, report: PlaybackReport) -> None:
        pending = self._pending
        saved = 11 <= report.command <= 30
        if report.command != 3 and not saved and report.seconds <= 0:
            return
        if report.command == 3:
            if pending is not None:
                pending.confirmed = False
                pending.previous = None
            self._requested = None
            if self.state.segment >= 0:
                self._set_active(None)
                self._update(PlaybackState())
            return
        if pending is not None and report.command == pending.choice.mode:
            pending.confirmed = report.seconds > 0
            if pending.previous is None:
                pending.previous = self.state
                pending.previous_active = self.active_selection
                pending.next_tick = self._timer.when() if self._timer is not None else None
            selection = pending.choice
            active = None
        elif saved:
            active = selection = self._saved.get(report.command)
            if selection is None:
                # An unknown mode can invalidate a stop without replacing
                # either the displayed countdown or its rollback snapshot.
                if pending is not None:
                    pending.confirmed = False
                    pending.previous_active = None
                self._set_active(None)
                if self.state.selection is not None or report.seconds == 0:
                    return
        else:
            selection = self._requested
            if selection is None or selection.saved:
                selection = self._cached
            if selection is None:
                return
            active = selection
        if pending is not None and selection is not pending.choice:
            pending.confirmed = False
            pending.previous = None
        mode = selection.mode if selection is not None else report.command
        total = (
            self.state.total
            if (selection, report.segment, mode) == (self.state.selection, self.state.segment, self.state.reported_mode)
            else max(1, min(report.seconds, 86400))
        )
        # DP61 has no selection revision. Prior choices and cached fallback
        # can still supply the countdown, but cannot arm a global termination.
        confirmed = active is not None and active is self._requested and active.mode == report.command
        self._set_active(active if confirmed and report.seconds > 0 else None)
        self._update(PlaybackState(selection, report.segment, report.seconds, total, mode))

    def _set_active(self, selection: ProgramSelection | None) -> None:
        if self.active_selection != selection:
            self.selection_epoch += 1
            self.active_selection = selection

    def _update(self, state: PlaybackState, *, next_tick: float | None = None) -> None:
        self._cancel_timer()
        self.state = state
        self._publish(state)
        if state.remaining > 0:
            loop = asyncio.get_running_loop()
            self._timer = loop.call_at(loop.time() + 1 if next_tick is None else next_tick, self._tick)

    def _tick(self) -> None:
        self._timer = None
        if self.state.remaining > 1:
            self._update(replace(self.state, remaining=self.state.remaining - 1))
        else:
            if self.active_selection is self._requested:
                self._requested = None
            self._set_active(None)
            self._update(PlaybackState())

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def disconnect(self) -> None:
        self._cancel_timer()
        self.state = PlaybackState()
        self.active_selection = None
        self.selection_epoch += 1
        self._requested = self._cached = None
        self._saved.clear()
        self._pending = None
