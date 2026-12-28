"""Stop a position the bed finishes by itself.

Some boxes run a preset on after its release and ignore the ordinary STOP meanwhile.
Their apps end it with an interrupt command, or an owner ends it with a motor key.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Generator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Final

from ..command_scheduler import PAIRED_CLEANUP_STOP, current_command_context, note_frame_skipped
from ..errors import BedNotConnectedError
from .base import CONTROLLER_GESTURE_RELEASE, MOVEMENT_RELEASE, BedController
from .cancellation import settled

if TYPE_CHECKING:
    from bleak import BleakClient

type _Send = Callable[[], Awaitable[object]]

SIDES: Final = ("left", "right")
# A save runs from the start of the hold, a moment before its first key is out.
_SAVE_SLACK_S: Final = 0.05
BOTH_SIDES: Final = 2


@dataclass
class _SavePress:
    controller: RunningPosition
    started_at: float | None = None
    side: int = BOTH_SIDES


_SAVE_PRESS: ContextVar[_SavePress | None] = ContextVar("position_save_press", default=None)


class _ExpiredTap(Exception):
    """A delayed Stop key would start a new movement."""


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
    # Shorter frames hold nothing down: they wake the box or ask for its state.
    shortest_key: int = 5
    # A key is going out that neither starts nor supersedes a position.
    _position_untouched: bool = False
    # The link a Stop's motor key belongs to, while that key goes out.
    _tap_client: BleakClient | None = None
    _tap_written_at: float | None = None
    # The link whose last key was the app's interrupt.
    _interrupted_client: BleakClient | None = None

    @property
    def _interrupted(self) -> bool:
        """Whether the interrupt was the last key on this link, so no key is down.

        An ordinary STOP must not follow it by itself. If the STOP before the interrupt
        got lost, that one would start the position it was meant to end.
        """
        return self._interrupted_client is not None and self._interrupted_client is self.client

    def _frame_submitted(self, frame: bytes) -> None:
        """A recall counts from here: a failed write may still have reached the bed."""
        if self._tap_client is not None and self._supersedes_position(frame):
            # The first tap must still have a position to interrupt. A refresh
            # belongs to the key already sent, even for a last-second Stop.
            if self._tap_written_at is None:
                expired = not self._position_may_run
            else:
                expired = asyncio.get_running_loop().time() - self._tap_written_at >= self.position_window_s
            if expired:
                note_frame_skipped()
                raise _ExpiredTap
        if self._needs_release(frame):
            self._interrupted_client = None
        if self._starts_position(frame):
            self._position_started(self._frame_side(frame))

    def _frame_written(self, frame: bytes) -> None:
        if self._supersedes_position(frame):
            if self._tap_client is not None:
                self._tap_written_at = asyncio.get_running_loop().time()
            self._position_ended(self._frame_side(frame))

    def _needs_release(self, frame: bytes) -> bool:
        return len(frame) >= self.shortest_key

    def _starts_position(self, frame: bytes) -> bool:
        return frame in self.position_frames

    def _supersedes_position(self, frame: bytes) -> bool:
        return frame in self.motor_frames

    def _frame_side(self, frame: bytes) -> int:
        """Which side of a bed with two on one link a frame is for: 0, 1 or ``BOTH_SIDES``."""
        return BOTH_SIDES

    def _scoped_side(self) -> int:
        """The side the current command is for, as ``_frame_side`` counts them."""
        return SIDES.index(self.command_side) if self.command_side in SIDES else BOTH_SIDES

    def _position_started(self, side: int = BOTH_SIDES) -> None:
        if self._position_untouched:
            return
        now = asyncio.get_running_loop().time()
        pressing = _SAVE_PRESS.get()
        if pressing is not None and pressing.controller is self and pressing.started_at is None:
            pressing.started_at, pressing.side = now, side
        self._coordinator.position_started_at = now
        self._coordinator.position_sides |= dict.fromkeys(sides_of(side), now)

    def _position_lasts(self, seconds: float) -> None:
        """Count what just started as running this long: a program outlasts any travel."""
        self._coordinator.position_sides = {
            side: started + seconds - self.position_window_s
            for side, started in self._coordinator.position_sides.items()
        }

    def _position_ended(self, side: int = BOTH_SIDES) -> None:
        """A motor key on one side leaves the other side's position running."""
        if self._position_untouched:
            return
        for ended in sides_of(side):
            self._coordinator.position_sides.pop(ended, None)
        self._coordinator.position_started_at = max(
            self._coordinator.position_sides.values(), default=None
        )

    @property
    def _running_sides(self) -> frozenset[int]:
        """The sides whose position may still run. A bed without sides has both."""
        now = asyncio.get_running_loop().time()
        return frozenset(
            side for side, started in self._coordinator.position_sides.items()
            if now - started < self.position_window_s
        )

    @property
    def _stops_both_sides(self) -> bool:
        """Whether this Stop is for both sides of a bed with two on one link."""
        return self.command_side == "both"

    @contextlib.contextmanager
    def _no_recall(self) -> Generator[None]:
        """Leave the time alone for a key that neither starts nor supersedes a position."""
        self._position_untouched = True
        try:
            yield
        finally:
            self._position_untouched = False

    @contextlib.contextmanager
    def _save_hold(self, save_ms: int | None) -> Generator[None]:
        """End the position a recall key started once the key was held until the bed saves.

        Held from its first submission to the end of the refresh, or until it is let go.
        """
        if save_ms is None:
            yield
            return

        client = self.client
        context = current_command_context()
        press = _SavePress(self)
        token = _SAVE_PRESS.set(press)

        def finish() -> None:
            if press.started_at is None or client is None or self.client is not client:
                return
            if not client.is_connected:
                return
            ended = asyncio.get_running_loop().time()
            if context is not None and context.cancellation_started_at is not None:
                ended = min(ended, context.cancellation_started_at)
            if ended - press.started_at + _SAVE_SLACK_S >= save_ms / 1000:
                self._position_ended(press.side)

        try:
            yield
        except asyncio.CancelledError:
            finish()
            raise
        else:
            finish()
        finally:
            _SAVE_PRESS.reset(token)

    def _position_saved(self, cancel: asyncio.Event, side: int = BOTH_SIDES) -> None:
        """A recall key held until the bed saves with it moves nothing. Cut short, it recalls."""
        if not cancel.is_set():
            self._position_ended(side)

    @property
    def _position_may_run(self) -> bool:
        """Whether this Stop has a position to end. Letting go of a key never does."""
        return bool(self._running_sides & {*sides_of(self._scoped_side())}) and not only_releases()

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        """A position runs on when a pair closes this side's link."""
        return self._position_may_run

    async def _write_gatt_with_retry(
        self, char_uuid: str, command: bytes, *args: Any, **kwargs: Any
    ) -> None:
        # A caller's own transport write can still refuse the frame, so that caller reports it.
        if kwargs.get("write_operation") is None:
            kwargs["on_submit"] = _both(kwargs.get("on_submit"), self._frame_submitted, command)
        kwargs["on_write"] = _both(kwargs.get("on_write"), self._frame_written, command)
        if kwargs.get("expected_client") is None:
            # The writer picks the link only once it is its turn.
            kwargs["expected_client"] = self._tap_client
        await super()._write_gatt_with_retry(char_uuid, command, *args, **kwargs)

    async def _press_then_stop(
        self, tap: _Send, stop: _Send | None, *, repeat: bool = False,
        interval_s: float | None = None,
        prepare: _Send | None = None,
    ) -> None:
        """While a position may run, end it with a key press, which ``stop`` then releases.

        The key also replaces a position still waiting for its release. A Stop for both
        sides of a bed only presses it on the one that runs. Pass no ``stop`` if the app
        only ends the key's refresh, and ``prepare`` for a transport that needs waking
        before the first press.
        """
        self._tap_written_at = None
        if not self._position_may_run:
            if stop is not None:
                await stop()
            return

        interval = self.tap_hold_s if interval_s is None else interval_s
        running = self._running_sides
        alone = len(running) == 1 and self._stops_both_sides

        client = self.client

        def require_original_link() -> None:
            if client is None or self.client is not client or not client.is_connected:
                raise BedNotConnectedError

        async def press_key() -> None:
            require_original_link()
            self._tap_client = client
            try:
                await tap()
            except _ExpiredTap:
                return
            except Exception:
                require_original_link()
                raise
            finally:
                self._tap_client = None

        async def refresh(at: float) -> None:
            await asyncio.sleep(max(0, at - asyncio.get_running_loop().time()))
            await press_key()

        async def press() -> None:
            with self.side_scope(SIDES[min(running)] if alone else None), self._no_recall():
                if prepare is not None:
                    await prepare()
                if repeat:
                    next_tick = asyncio.get_running_loop().time() + interval
                    await _send_both(press_key, lambda: refresh(next_tick))
                else:
                    await press_key()
                    await asyncio.sleep(interval)
                require_original_link()

        if stop is None:
            await settled(press())
        else:
            await settled(_send_both(press, lambda: self._let_go(stop), finish_on_cancel=True))

    async def _let_go(self, release: _Send) -> None:
        """Repeat a failed release once: no key may stay down on a link that is still up."""
        client, context = self.client, current_command_context()
        wrote_before = context is not None and context.wrote
        if context is not None:
            context.wrote = False  # Until the end, whether the release went out.
        try:
            try:
                await release()
            except (Exception, asyncio.CancelledError):
                if client is None or self.client is not client or not client.is_connected:
                    raise
                await release()
            if context is not None and not context.wrote and (
                client is None or not client.is_connected
            ):
                raise BedNotConnectedError  # Many controllers skip a release whose link is gone.
        finally:
            if context is not None:
                context.wrote |= wrote_before

    async def _stop_then_interrupt(self, stop: _Send, interrupt: _Send | None) -> None:
        """Send the app's interrupt command last. None if it could move a bed standing still.

        On these boxes the ordinary STOP is also what sets a recalled position moving
        (#372). If a recall never got its release, this STOP starts it, so the
        interrupt has to follow.
        """
        if only_releases():
            if not self._interrupted:
                await stop()
            return
        self._interrupted_client = None  # A pressed Stop always sends its STOP.
        if interrupt is None:
            await stop()
            return

        async def last() -> None:
            await interrupt()
            self._interrupted_client = self.client

        await settled(_send_both(stop, last, finish_on_cancel=True))


def sides_of(side: int) -> tuple[int, ...]:
    return (side,) if side in (0, 1) else (0, 1)


def only_releases() -> bool:
    """Whether nobody pressed this STOP: it lets a key go, or cleans up after a movement."""
    return (
        CONTROLLER_GESTURE_RELEASE.get()
        or MOVEMENT_RELEASE.get()
        or PAIRED_CLEANUP_STOP.get() is not None
    )


async def _send_both(first: _Send, second: _Send, *, finish_on_cancel: bool = False) -> None:
    """Try both steps. A cleanup step can also run after cancellation."""
    try:
        await first()
    except (Exception, asyncio.CancelledError) as error:
        if finish_on_cancel or not isinstance(error, asyncio.CancelledError):
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await second()
        raise
    await second()


def _both(
    first: Callable[[], None] | None, note: Callable[[bytes], None], frame: bytes
) -> Callable[[], None]:
    def call() -> None:
        if first is not None:
            first()  # It can still refuse the frame.
        note(frame)

    return call
