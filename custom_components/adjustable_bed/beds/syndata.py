"""Shared serial/PID family physical-session fences and settled cleanup."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

from ..command_scheduler import (
    Delivery,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_release_failed,
)
from ..controller_state import StateUpdate
from .base import BedController
from .cancellation import cancellable, settled


class _MotionWindowEnded(Exception):
    """A queued movement expired before the link was available."""


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic


class SynDataController(BedController):
    """One captured client and characteristic per operation, never a replacement link."""

    _link: Link | None = None
    write_response: bool = True
    settle_writes: bool = False

    def _live(self, link: Link | None = None) -> Link:
        current = self._link
        if (
            current is None
            or self._coordinator.controller is not self
            or (link is not None and current is not link)
            or self.client is not current.client
            or not current.client.is_connected
        ):
            raise ConnectionError("Serial/PID physical session changed")
        return current

    async def _send(
        self, frame: bytes | Callable[[], bytes], link: Link, *, cleanup: bool = False
    ) -> None:
        self._live(link)

        def verify() -> None:
            self._live(link)

        await self._write_gatt_with_retry(
            link.write.uuid,
            frame if isinstance(frame, bytes) else b"",
            1,
            0,
            asyncio.Event() if cleanup else self._coordinator.cancel_command,
            response=self.write_response,
            characteristic=link.write,
            expected_client=link.client,
            before_write=verify,
            command_factory=None if isinstance(frame, bytes) else frame,
            settle_write=self.settle_writes,
            track_command_write=True,
        )

    async def _release(self, link: Link, frame: bytes, delay_ms: int = 0) -> None:
        async def release() -> None:
            if delay_ms:
                await asyncio.sleep(delay_ms / 1000)
            if (
                self._coordinator.controller is self
                and self._link is link
                and self.client is link.client
                and link.client.is_connected
            ):
                await self._send(frame, link, cleanup=True)

        task = asyncio.create_task(release())
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        task.result()
        if cancelled:
            raise asyncio.CancelledError

    def _current(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.controller is self
        )

    @contextmanager
    def _sent(
        self, *updates: StateUpdate, commit: Callable[[], None] | None = None
    ) -> Generator[None]:
        """Publish the values, and ``commit`` app-local ones, once their frame was sent."""
        link = self._live()

        def committed(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and self._current(link) and commit is not None:
                commit()

        with (
            self.sent_state(*updates, is_current=lambda: self._current(link)),
            delivered(committed),
        ):
            yield

    async def _command(
        self,
        build: Callable[[], bytes],
        *,
        link: Link | None = None,
        cleanup: bool = False,
        expires: Callable[[], float] | None = None,
    ) -> None:
        """Send one frame; ``build`` takes its serial only when the frame is due."""
        captured = self._live(link)

        def frame() -> bytes:
            if expires is not None and asyncio.get_running_loop().time() >= expires():
                note_frame_skipped()
                raise _MotionWindowEnded
            return build()

        if not cleanup and self._coordinator.cancel_command.is_set():
            note_frame_skipped()
            raise asyncio.CancelledError
        await self._send(frame if expires is not None else frame(), captured, cleanup=cleanup)
        if not cleanup and self._coordinator.cancel_command.is_set():
            raise asyncio.CancelledError

    async def _press(
        self,
        link: Link,
        build: Callable[[], bytes],
        duration_ms: int,
        interval_ms: int,
        *,
        pace_from_submission: bool = False,
    ) -> bool:
        """Send a movement frame, again every interval, until its time is up.

        The caller releases it. Returns whether the press ran its whole time.
        """
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        context = current_command_context()
        start = loop.time()
        deadline = start + duration_ms / 1000
        scheduled_at = start
        next_at = start

        def paced_frame() -> bytes:
            nonlocal next_at
            # The writer calls this under the GATT lock, after admission.
            delay = loop.time() - scheduled_at
            if delay > 1e-9:  # Ignore roundoff at the scheduled tick.
                next_at += delay
            return build()

        def expires() -> float:
            # A renewal can move the deadline even while waiting for the BLE lock.
            if (
                context is not None
                and context.cancel_event is cancel
                and context.hold_deadline is not None
            ):
                return min(deadline, context.hold_deadline)
            return deadline

        try:
            # Integer offsets keep the release instant out of the press sequence
            # even if a timer wakes early.
            for offset in range(0, duration_ms, interval_ms):
                scheduled_at = start + offset / 1000
                if cancel.is_set() or max(loop.time(), scheduled_at) >= expires():
                    break
                next_at = start + (offset + interval_ms) / 1000
                await self._command(
                    paced_frame if pace_from_submission else build, link=link, expires=expires
                )
                await cancellable(
                    asyncio.sleep(max(0, min(deadline, next_at) - loop.time())), cancel
                )
            return not cancel.is_set()
        except _MotionWindowEnded:
            return False

    async def _release_burst(
        self,
        link: Link,
        build: Callable[[], bytes],
        offsets_ms: Sequence[int],
        *,
        primary_error: BaseException | None = None,
    ) -> bool:
        """Send every STOP of a release on its own link, whatever interrupts the caller.

        Returns whether any STOP was sent; none is once the link is gone.
        """

        sent = False

        async def release() -> None:
            nonlocal sent
            loop = asyncio.get_running_loop()
            start = loop.time()
            failures: list[Exception] = []
            for at in offsets_ms:
                await asyncio.sleep(max(0, start + at / 1000 - loop.time()))
                if not self._current(link):
                    note_frame_skipped()
                    break
                try:
                    await self._command(build, link=link, cleanup=True)
                    sent = True
                except (BleakError, ConnectionError, TimeoutError) as error:
                    failures.append(error)
            if failures:
                first = failures[0]
                for failure in failures[1:]:
                    first.add_note(f"Another STOP frame failed: {failure!r}")
                raise first

        try:
            await settled(release())
        except BaseException as error:
            if primary_error is None:
                raise
            primary_error.add_note(f"STOP cleanup also failed: {error!r}")
            if isinstance(error, Exception):
                note_release_failed(error)
        return sent
