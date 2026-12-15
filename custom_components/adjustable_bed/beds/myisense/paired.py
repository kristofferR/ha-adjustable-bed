"""Share only the selected receiver's foot pulses across two reserved Flex lanes."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Protocol

from ...errors import BedNotConnectedError
from ..cancellation import cancellable

if TYPE_CHECKING:
    from bleak import BleakClient

    from ..base import BedController
    from .controller import Base


class Writer(Protocol):
    def __call__(self, frame: bytes, /, *, deadline: float) -> Awaitable[None]: ...


class Pair:
    """One admitted operation. Each writer stays on its own scheduler and link."""

    def __init__(self, *, pending: bool) -> None:
        self._links: list[tuple[Base, BleakClient, asyncio.Event]] = []
        self.opened = asyncio.get_running_loop().time() if pending else None
        self._frames: asyncio.Queue[tuple[bytes, float] | None] = asyncio.Queue()
        self.peer_reported = asyncio.Event()
        self._ack = asyncio.Event()
        self._ended = False

    @classmethod
    @contextmanager
    def admit(
        cls, members: Iterable[tuple[BedController | None, asyncio.Event]], *, pending: bool
    ) -> Generator[Pair]:
        from .controller import Base

        pair = cls(pending=pending)
        for controller, cancel in members:
            if not isinstance(controller, Base):
                raise BedNotConnectedError
            pair._links.append((controller, controller.live(), cancel))
        if len(pair._links) != 2:
            raise BedNotConnectedError
        for controller, _, _ in pair._links:
            controller.linked_operation = pair
        try:
            yield pair
        finally:
            for controller, _, _ in pair._links:
                controller.linked_operation = None

    def abort(self) -> None:
        for _, _, cancel in self._links:
            cancel.set()

    def check(self) -> None:
        """Recheck both original reservations at the last possible write boundary."""
        for controller, link, cancel in self._links:
            if cancel.is_set():
                raise asyncio.CancelledError
            if controller.linked_operation is not self or controller.live() is not link:
                raise BedNotConnectedError

    async def run(self, operation: Callable[[], Awaitable[None]]) -> None:
        token = current_pair.set(self)
        try:
            self.check()
            await operation()
        except BaseException:
            self.abort()
            raise
        finally:
            current_pair.reset(token)
            self._ended = True
            self._ack.set()
            self._frames.put_nowait(None)

    async def send(
        self, frame: bytes, deadline: float, write: Writer, cancel: asyncio.Event
    ) -> None:
        if self._ended or cancel.is_set():
            raise BedNotConnectedError
        self._ack.clear()
        self._frames.put_nowait((frame, deadline))
        await write(frame, deadline=deadline)
        await cancellable(self._ack.wait(), cancel)
        if self._ended:
            raise BedNotConnectedError

    async def follow(self, write: Writer, cancel: asyncio.Event) -> None:
        while (pulse := await cancellable(self._frames.get(), cancel)) is not None:
            if self._ended:
                return
            frame, deadline = pulse
            async with asyncio.timeout_at(deadline):
                await write(frame, deadline=deadline)
            self._ack.set()


current_pair: ContextVar[Pair | None] = ContextVar("myisense_pair", default=None)
