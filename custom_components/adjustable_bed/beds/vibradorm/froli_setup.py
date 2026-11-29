"""Froli's captured-client ReadDIS queue, posted state changes and timers."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, cast

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic

from ...codec import vibradorm as codec
from ...command_scheduler import note_write_not_counted
from ...profiles.vibradorm import FROLI_CLOSE, FROLI_QUERY_STAGES
from ..cancellation import cancellable, settled
from .app import VibradormAppMetadata, VibradormAppMetadataProgress
from .vmat_setup import DIS_FIELDS, VMAT_SETTLE_S, validate_vmat_roles, vmat_characteristic

_LOGGER = logging.getLogger(__name__)
# HA's wait budget; an issued native stop remains owned after it expires.
FROLI_CLEANUP_WAIT_SECONDS = 2.0
_FROLI_UNSUBSCRIBE_WAIT_SECONDS = FROLI_CLEANUP_WAIT_SECONDS

if TYPE_CHECKING:
    from ...address_lock import ReentrantAddressLock


async def async_wait_froli_native[T](
    operation: Coroutine[Any, Any, T], details: dict[str, Any], *, deadline: float,
    cancel_event: asyncio.Event | None = None,
) -> T:
    """Bound a caller wait without cancelling an issued native operation."""
    if cancel_event is not None and cancel_event.is_set():
        operation.close()
        raise asyncio.CancelledError
    if deadline <= asyncio.get_running_loop().time():
        operation.close()
        raise TimeoutError("Froli setup wait budget expired")
    task = asyncio.create_task(operation)
    details["froli_native_operation"] = task

    async def wait() -> T:
        # Older shield futures report late errors despite the retained owner.
        await asyncio.wait((task,))
        return task.result()

    try:
        async with asyncio.timeout_at(deadline):
            return await cancellable(wait(), cancel_event)
    finally:
        if task.done():
            details.pop("froli_native_operation", None)
            try:
                task.result()
            except (Exception, asyncio.CancelledError):
                _LOGGER.debug("Froli native operation failed", exc_info=True)


async def async_finish_froli_setup(
    client: BleakClient, details: dict[str, Any], *, lock: ReentrantAddressLock,
    close_owed: bool, wait_seconds: float = FROLI_CLEANUP_WAIT_SECONDS, logger: logging.Logger = _LOGGER,
    on_release: Callable[[], None] | None = None,
) -> None:
    """Complete captured cleanup or transfer it to the existing address owner."""
    original = sys.exception()

    async def teardown() -> None:
        try:
            try:
                if client.is_connected and close_owed:
                    with contextlib.suppress(Exception):
                        await async_close_froli_setup(client)
            finally:
                # Bleak closes its D-Bus connection even after physical link loss.
                await client.disconnect()
                if client.is_connected:
                    raise ConnectionError("Froli setup connection did not disconnect")
        finally:
            if client.is_connected:
                lock.retain_setup_client(client, native_teardown=True)
            if on_release is not None:
                on_release()

    pending: asyncio.Task[object] | None = details.pop("froli_native_operation", None)
    if pending is not None:
        if not pending.done():
            lock.retain_setup_operation(client, pending, teardown)
            return
        try:
            pending.result()
        except (Exception, asyncio.CancelledError):
            logger.debug("Froli native operation failed before teardown", exc_info=True)
    task = asyncio.create_task(teardown())
    try:
        async with asyncio.timeout(wait_seconds):
            await asyncio.wait((task,))
            task.result()
    except (Exception, asyncio.CancelledError) as err:
        if not task.done():
            lock.retain_setup_operation(client, task)
        if isinstance(err, asyncio.CancelledError):
            raise
        if original is None and (not task.done() or client.is_connected):
            raise
    finally:
        if task.done():
            try:
                task.result()
            except (Exception, asyncio.CancelledError):
                logger.debug("Froli teardown operation failed", exc_info=True)


async def async_prepare_froli_pairing(
    client: BleakClient, *, basic: bool, deadline: float,
    cancel_event: asyncio.Event | None = None,
    metadata_progress: Callable[[VibradormAppMetadataProgress], None] | None = None,
    native_operations: dict[str, Any] | None = None,
) -> VibradormAppMetadata:
    """Run the proven seven requests before the caller creates the native bond.

    Posted-before callbacks cannot cascade synchronously within a notification.
    Queued stages retain their index, including duplicates enqueued by a timer.
    Late callbacks are fenced after completion, cancellation or link loss.
    """
    validate_vmat_roles(client, basic=basic, onboarding=True)
    loop = asyncio.get_running_loop()
    notify = vmat_characteristic(client, codec.RESPONSE_CHAR_UUID, "notify")
    queue: asyncio.Queue[int | Exception] = asyncio.Queue()
    current: int | None = None
    active = True
    timer: asyncio.TimerHandle | None = None
    posted: list[asyncio.Handle] = []
    values: dict[str, str] = {}
    operations = native_operations if native_operations is not None else {}

    def report(field: str, value: str) -> None:
        values[field] = value
        if metadata_progress is not None:
            metadata_progress(cast(VibradormAppMetadataProgress, {field: value}))

    def advance() -> None:
        nonlocal timer
        if not active:
            return
        if not client.is_connected:
            queue.put_nowait(ConnectionError("Froli setup link disconnected"))
            return
        if timer is not None:
            timer.cancel()
        if current is None:
            # The app dereferences null if DIS blocks its initial posted state.
            queue.put_nowait(ConnectionError("Froli setup timer expired before its first request"))
            return
        following = current + 1
        queue.put_nowait(following)
        if following < len(FROLI_QUERY_STAGES):
            timer = loop.call_later(FROLI_QUERY_STAGES[following][3], advance)

    def before(index: int) -> None:
        nonlocal current
        if active and client.is_connected:
            current = index

    def callback(sender: BleakGATTCharacteristic, raw: bytearray | None) -> None:
        if (
            not active or not client.is_connected
            or sender.uuid.lower() != notify.uuid.lower() or sender.handle != notify.handle
        ):
            return
        value, progresses = codec.froli_setup_response(current, bytes(raw) if raw is not None else None)
        if value is not None and current is not None:
            report(FROLI_QUERY_STAGES[current][0], value)
        if progresses:
            advance()

    subscribed = False
    try:
        async with asyncio.timeout_at(deadline):
            await cancellable(asyncio.sleep(VMAT_SETTLE_S), cancel_event)
            subscribed = True
            await async_wait_froli_native(
                client.start_notify(notify, callback), operations,
                deadline=deadline, cancel_event=cancel_event,
            )
            # ReadDIS starts this timer while its atomic DIS reads are queued.
            timer = loop.call_later(FROLI_QUERY_STAGES[0][3], advance)
            for field, uuid in DIS_FIELDS:
                raw = await async_wait_froli_native(
                    client.read_gatt_char(vmat_characteristic(client, uuid, "read")), operations,
                    deadline=deadline, cancel_event=cancel_event,
                )
                if raw is None:
                    raise ConnectionError("Froli Device Information read returned no value")
                report(field, codec.decode_text(bytes(raw)))
            if not queue.empty():
                failure = queue.get_nowait()
                if isinstance(failure, Exception):
                    raise failure
            index = 0
            while index < len(FROLI_QUERY_STAGES):
                if not client.is_connected:
                    raise ConnectionError("Froli setup link disconnected")
                posted.append(loop.call_soon(before, index))
                await cancellable(settled(client.write_gatt_char(
                    vmat_characteristic(client, codec.CBI_CHAR_UUID, "write-without-response"),
                    FROLI_QUERY_STAGES[index][1], response=False,
                )), cancel_event)
                note_write_not_counted()
                next_stage = await cancellable(queue.get(), cancel_event)
                if isinstance(next_stage, Exception):
                    raise next_stage
                index = next_stage
            return VibradormAppMetadata(
                values["model"], values["firmware"], values["software"],
                values.get("main_firmware_article"),
            )
    finally:
        active = False
        if timer is not None:
            timer.cancel()
        for handle in posted:
            handle.cancel()
        if subscribed:
            original = sys.exception()
            pending: asyncio.Task[object] | None = operations.pop("froli_native_operation", None)

            async def unsubscribe() -> None:
                if pending is not None:
                    try:
                        await pending
                    except (Exception, asyncio.CancelledError):
                        _LOGGER.debug("Froli setup operation failed before unsubscribe", exc_info=True)
                await client.stop_notify(notify)

            try:
                if native_operations is None:
                    # Standalone callers have no HA address owner to transfer
                    # to, so drain the issued operation rather than cancel it.
                    await settled(unsubscribe())
                else:
                    await async_wait_froli_native(
                        unsubscribe(), operations,
                        deadline=loop.time() + _FROLI_UNSUBSCRIBE_WAIT_SECONDS,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                if original is None:
                    raise
                _LOGGER.debug("Froli unsubscribe failed after setup failure", exc_info=True)


async def async_close_froli_setup(client: BleakClient) -> None:
    """Send the independently verified close once, on this setup-owned client."""
    async with asyncio.timeout(2):
        await settled(client.write_gatt_char(
            vmat_characteristic(client, codec.CBI_CHAR_UUID, "write-without-response"),
            FROLI_CLOSE, response=False,
        ))
        note_write_not_counted()
