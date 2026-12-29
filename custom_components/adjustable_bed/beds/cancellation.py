"""Awaiting work that must finish, or stop, around a cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from contextvars import Context

from ..errors import BedNotConnectedError


async def settled[T](
    operation: Coroutine[object, object, T], *,
    eager_start: bool | None = None,
    context: Context | None = None,
    on_cancel: Callable[[], None] | None = None,
) -> T:
    """Finish ``operation`` even when the caller is cancelled meanwhile, then re-raise.

    An in-flight write or release completes before cancellation can hand its
    wire lane to STOP. A failure of the operation itself takes precedence.
    ``eager_start`` lets safety work reserve its lane before this caller yields.
    ``on_cancel`` observes the first cancellation before the operation settles.
    """
    task = asyncio.create_task(operation, eager_start=eager_start, context=context)
    interrupted: asyncio.CancelledError | None = None
    while not task.done():
        try:
            # Wait for completion without cancelling the task or attaching a shield
            # that can report the failure before we retrieve it (CPython #156321).
            await asyncio.wait((task,))
        except asyncio.CancelledError as err:
            if interrupted is None and on_cancel is not None:
                on_cancel()
            interrupted = err
    result = task.result()
    if interrupted is not None:
        raise interrupted
    return result


async def attempt_all(
    steps: Iterable[Callable[[], Awaitable[object]]],
    *,
    link_is_current: Callable[[], bool] | None = None,
) -> None:
    """Run every step of a STOP or release, then raise the first failure.

    One lost write must not leave the other motors, sides or repeats without theirs.
    A lost link ends it. A caller that can verify its original session may
    distinguish a single backend ConnectionError from an actual disconnect.
    """
    failure: Exception | None = None
    for step in steps:
        try:
            if link_is_current is not None and not link_is_current():
                raise BedNotConnectedError()
            await step()
        except ConnectionError as error:
            if (
                not isinstance(error, BedNotConnectedError)
                and link_is_current is not None
                and link_is_current()
            ):
                failure = failure or error
                continue
            if failure is None:
                raise
            raise failure from error
        except Exception as error:  # noqa: BLE001 - raised once every step was tried
            failure = failure or error
    if failure is not None:
        raise failure


async def settled_within[T](operation: Coroutine[object, object, T], seconds: float) -> T:
    """Give a cancelled ``operation`` up to ``seconds`` to finish, then re-raise.

    A failure in that time is raised instead: its release may not have gone out.
    Starts eagerly, so nothing can change between the caller's checks and the write.
    """
    task = asyncio.create_task(operation, eager_start=True)
    try:
        await asyncio.wait((task,))
    except asyncio.CancelledError:
        try:
            await asyncio.wait((task,), timeout=seconds)
        finally:
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if not task.cancelled() and (error := task.exception()) is not None:
            raise error from None
        raise
    return task.result()


async def cancellable[T](
    operation: Coroutine[object, object, T],
    event: asyncio.Event | None,
    *,
    preserve_error: bool = False,
) -> T:
    """Cancel on the event and optionally preserve a failure while the operation settles."""
    if event is None:
        return await operation
    if event.is_set():
        operation.close()
        raise asyncio.CancelledError
    task = asyncio.create_task(operation)
    cancellation = asyncio.create_task(event.wait())
    try:
        done, _ = await asyncio.wait((task, cancellation), return_when=asyncio.FIRST_COMPLETED)
        if cancellation in done:
            raise asyncio.CancelledError
        return task.result()
    finally:
        for pending in (task, cancellation):
            if not pending.done():
                pending.cancel()
        if preserve_error:
            async def finish() -> None:
                await asyncio.gather(task, cancellation, return_exceptions=True)
                if not task.cancelled() and (error := task.exception()) is not None:
                    raise error

            await settled(finish())
        else:
            await asyncio.gather(task, cancellation, return_exceptions=True)
