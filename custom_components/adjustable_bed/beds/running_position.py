"""Stop a position the bed finishes by itself.

Some boxes run a preset on after its release and ignore the ordinary STOP meanwhile.
Their apps end it with an interrupt command, or an owner ends it with a motor key.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

from .base import CONTROLLER_GESTURE_RELEASE, BedController
from .cancellation import settled

type _Send = Callable[[], Awaitable[object]]


class RunningPosition(BedController):
    """Remembers that a position may still run, and stops it.

    The time lives on the coordinator: a position outlives its connection, and the
    controller does not. A motor key supersedes the position. A Stop does not clear
    it, because these beds confirm no key and the one it sends can get lost.
    """

    # Longer than any preset's full travel on the tested Sealy Element (~30 s).
    position_window_s: ClassVar[float] = 45.0
    # The apps' own refresh interval. Without it an Okin box missed a key (#368).
    tap_hold_s: ClassVar[float] = 0.1
    # Frames that start a position, or move a motor. A controller that does not send
    # through the shared writer reports them to the two methods below.
    position_frames: frozenset[bytes] = frozenset()
    motor_frames: frozenset[bytes] = frozenset()

    def _frame_submitted(self, frame: bytes) -> None:
        """A recall counts from here: a failed write may still have reached the bed."""
        if frame in self.position_frames:
            self._position_started()

    def _frame_written(self, frame: bytes) -> None:
        if frame in self.motor_frames:
            self._position_ended()

    def _position_started(self) -> None:
        self._coordinator.position_started_at = asyncio.get_running_loop().time()

    def _position_ended(self) -> None:
        self._coordinator.position_started_at = None

    @property
    def _position_may_run(self) -> bool:
        started = self._coordinator.position_started_at
        return (
            started is not None
            and asyncio.get_running_loop().time() - started < self.position_window_s
        )

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        """A position runs on when a pair closes this side's link."""
        return self._position_may_run and not CONTROLLER_GESTURE_RELEASE.get()

    async def _write_gatt_with_retry(
        self, char_uuid: str, command: bytes, *args: Any, **kwargs: Any
    ) -> None:
        kwargs["on_submit"] = _both(self._frame_submitted, command, kwargs.get("on_submit"))
        kwargs["on_write"] = _both(self._frame_written, command, kwargs.get("on_write"))
        await super()._write_gatt_with_retry(char_uuid, command, *args, **kwargs)

    async def _press_then_stop(self, tap: _Send, stop: _Send) -> None:
        """While a position may run, end it with a key press, which ``stop`` then releases.

        The key also replaces a position still waiting for its release.
        """
        if not self._position_may_run:
            await stop()
            return
        started = self._coordinator.position_started_at

        async def press() -> None:
            try:
                await tap()
                await asyncio.sleep(self.tap_hold_s)
            finally:
                self._coordinator.position_started_at = started

        await settled(_send_both(press, stop))

    async def _stop_then_interrupt(self, stop: _Send, interrupt: _Send) -> None:
        """Send the app's interrupt command last.

        On these boxes the ordinary STOP is also what sets a recalled position moving
        (#372). If a recall never got its release, this STOP starts it, so the
        interrupt has to follow.
        """
        await settled(_send_both(stop, interrupt))


async def _send_both(first: _Send, second: _Send) -> None:
    """Try the second even when the first fails, whatever the reason. Report the first failure."""
    try:
        await first()
    except Exception:
        with contextlib.suppress(Exception):
            await second()
        raise
    await second()


def _both(
    note: Callable[[bytes], None], frame: bytes, then: Callable[[], None] | None
) -> Callable[[], None]:
    def call() -> None:
        note(frame)
        if then is not None:
            then()

    return call
