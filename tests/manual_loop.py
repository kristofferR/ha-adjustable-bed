"""An event loop's clock and timers for entity tests, moved by hand."""

from __future__ import annotations

from collections.abc import Callable


class ManualTimer:
    def __init__(self, when: float, callback: Callable[..., None], args: tuple[object, ...]) -> None:
        self._when = when
        self._call = lambda: callback(*args)
        self.done = False

    def cancel(self) -> None:
        self.done = True

    def run(self, now: float) -> None:
        if not self.done and self._when <= now:
            self.done = True
            self._call()


class ManualLoop:
    def __init__(self) -> None:
        self._now = 1000.0
        self._timers: list[ManualTimer] = []

    def time(self) -> float:
        return self._now

    def call_later(
        self, delay: float, callback: Callable[..., None], *args: object
    ) -> ManualTimer:
        timer = ManualTimer(self._now + delay, callback, args)
        self._timers.append(timer)
        return timer

    def advance(self, seconds: float) -> None:
        """Move the clock and run every timer due by then."""
        self._now += seconds
        for timer in list(self._timers):
            timer.run(self._now)
