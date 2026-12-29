"""GATT writes with retry, pacing, cancellation and command tracing."""

from __future__ import annotations

import asyncio
import inspect
import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, nullcontext, suppress
from typing import TYPE_CHECKING, Any

from bleak import BleakClient
from bleak.exc import BleakError

from ..command_scheduler import (
    current_command_context,
    gatt_frame_admission,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
    submit_gatt_first_frame,
)
from ..diagnostic_payloads import format_payload
from ..errors import BedNotConnectedError
from .cancellation import settled

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)


async def _wait_for_repeat(delay: float, cancel: asyncio.Event) -> None:
    # Lease expiry only signals the event. Wake the movement loop so its
    # release can run promptly, leaving cleanup's own repeat spacing alone.
    context = current_command_context()
    if context is not None and context.lease is not None and cancel is context.cancel_event:
        with suppress(TimeoutError):
            await asyncio.wait_for(cancel.wait(), delay)
    else:
        await asyncio.sleep(delay)


class GattWriteDeadlineExpired(TimeoutError):
    """An absolute GATT write deadline expired."""


@asynccontextmanager
async def gatt_write_deadline(deadline: float) -> AsyncGenerator[None]:
    """Identify our deadline expiry without reclassifying backend errors."""
    timeout = asyncio.timeout_at(deadline)
    cancellation = None
    try:
        async with timeout:
            try:
                yield
            except asyncio.CancelledError as err:
                cancellation = err
                raise
    except TimeoutError as err:
        if timeout.expired() and cancellation is not None and err.__cause__ is cancellation:
            raise GattWriteDeadlineExpired() from err
        raise


class GattWriter(ABC):
    """Write commands to the live client under the controller's BLE lock."""

    _coordinator: AdjustableBedCoordinator
    _ble_lock: asyncio.Lock

    @property
    @abstractmethod
    def client(self) -> BleakClient | None:
        """Return the BLE client."""

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        """Return a safe diagnostic representation of a command."""
        return format_payload(command)

    def loggable_hex(self, command: bytes) -> str:
        """Return the command's hex for a log line, redacted as the trace is."""
        payload = self._format_command_trace_payload(command)
        return str(payload.get("hex", "**REDACTED**")) if payload else "**REDACTED**"

    def _record_command_trace(
        self,
        char_uuid: str,
        command: bytes,
        *,
        response: bool,
        repeat_count: int = 1,
        repeat_delay_ms: int = 0,
        command_origin: str | None = None,
        characteristic: BleakGATTCharacteristic | None = None,
    ) -> None:
        """Record a write for support bundles.

        ``_write_gatt_with_retry`` calls this itself. A controller with its own
        write loop calls it once per run of identical writes; the origin then
        defaults to the function that called that write method.
        """
        payload = self._format_command_trace_payload(command)
        if payload is None:
            return
        if command_origin is None:
            frame = inspect.currentframe()
            caller = frame.f_back.f_back if frame and frame.f_back else None
            command_origin = caller.f_code.co_name if caller else None
        handle: int | None = getattr(characteristic, "handle", None)
        client = self.client
        if characteristic is None and client is not None and client.services:
            for service in client.services:
                for discovered in service.characteristics:
                    if discovered.uuid == char_uuid:
                        handle = getattr(discovered, "handle", None)
                        break
                if handle is not None:
                    break
        self._coordinator.record_command_trace(
            payload=payload,
            characteristic_uuid=char_uuid,
            characteristic_handle=handle,
            response=response,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            command_origin=command_origin,
            controller_class=type(self).__name__,
        )

    @asynccontextmanager
    async def _gatt_write_lane(self, skip_if_busy: bool) -> AsyncGenerator[bool]:
        if not skip_if_busy:
            async with self._ble_lock:
                yield True
            return
        try:
            async with asyncio.timeout(0):
                await self._ble_lock.acquire()
        except TimeoutError:
            yield False
            return
        try:
            yield True
        finally:
            self._ble_lock.release()

    async def _write_gatt_with_retry(
        self,
        char_uuid: str,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        response: bool = True,
        log_errors: bool = True,
        wall_clock_pacing: bool = False,
        on_write: Callable[[], None] | None = None,
        characteristic: BleakGATTCharacteristic | None = None,
        expected_client: BleakClient | None = None,
        before_write: Callable[[], None] | None = None,
        command_factory: Callable[[], bytes] | None = None,
        track_command_write: bool = True,
        settle_write: bool = False,
        write_timeout: float | None = None,
        write_deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        on_settled_write_cancel: Callable[[], None] | None = None,
        skip_if_busy: bool = False,
        write_operation: Callable[[bytes], Awaitable[None]] | None = None,
        lane_reserved: bool = False,
    ) -> None:
        """Write a command to a GATT characteristic with retry support.

        This is a helper method that handles the common pattern of:
        - Checking connection state
        - Writing to a characteristic with optional response
        - Repeating the command with delays
        - Checking for cancellation between writes

        Args:
            char_uuid: The characteristic UUID to write to
            command: The command bytes to send
            repeat_count: Number of times to repeat the command (default: 1)
            repeat_delay_ms: Delay between repeats in milliseconds (default: 100)
            cancel_event: Optional event that signals cancellation. If set,
                         the command loop will exit early. An event of its own,
                         rather than the running command's, marks a release that
                         must reach the bed: a failed write does not skip its
                         repeats, and the first failure is raised after them.
            response: Whether to wait for a write response from the device.
                     True = write-with-response (more reliable, slower) [default]
                     False = write-without-response (faster, less reliable)
            log_errors: Whether to log BleakError failures at ERROR level.
                     Set to False for callers that recover from expected errors
                     (e.g. Linak's post-connect auth-window probes).
            wall_clock_pacing: Measure the repeat interval from the start of each
                     write, so BLE round-trip time is absorbed into the interval
                     instead of added to it.
            on_write: Called synchronously after each successful GATT write,
                     before any repeat delay or cancellation can interrupt it.
            characteristic: Exact discovered destination when duplicate UUIDs
                     require a particular characteristic instance.
            expected_client: Optional connection identity checked after acquiring
                     the BLE lock. Releases default to the client at entry.
            before_write: Synchronous validation immediately before transmission,
                     under the BLE lock, after all connection and cancellation checks.
            command_factory: Rebuild a caller's mode-dependent frame at the final
                     dispatch boundary, after validation and before tracing/writing.
            track_command_write: Whether this write is the running command's
                     frame. Set False for writes that only prepare the link.
            settle_write: Finish and record a submitted write before propagating
                     cancellation. Lock acquisition stays cancellable.
            write_timeout: Deadline for the backend write itself, including when
                     caller cancellation waits for that submitted write to settle.
            write_deadline: Absolute event-loop deadline shared with the caller's
                     lock wait. If both limits are specified, use the earlier one.
            on_submit: Called immediately before invoking the backend write.
            on_settled_write_cancel: Called when the caller is first cancelled
                     during a submitted write, before waiting for it to finish.
            skip_if_busy: Probe for an available write slot. The caller owns
                     delivery accounting if all eligible slots are busy.
            write_operation: Use a caller-owned transport write under the same
                     lane, timeout, settlement and delivery accounting.
            lane_reserved: The caller holds the BLE lock through the entire
                     operation and its release. Do not acquire it again.

        Raises:
            BedNotConnectedError: If not connected to the bed
            BleakError: If the GATT write fails
        """
        client = self.client
        if client is None or not client.is_connected:
            _LOGGER.debug("Cannot write command: BLE client not connected")
            raise BedNotConnectedError

        running_cancel = self._coordinator.cancel_command
        effective_cancel = cancel_event or running_cancel
        releasing = cancel_event is not None and cancel_event is not running_cancel
        if releasing and expected_client is None:
            # A reconnect during the repeat delay must not inherit this release.
            expected_client = client
        failure: Exception | None = None
        logged_command = self.loggable_hex(command)
        if lane_reserved and not self._ble_lock.locked():
            raise RuntimeError("The caller must hold the BLE lock")

        _LOGGER.debug(
            "GATT write to %s (%s): %s (response=%s, repeat=%d, delay=%dms, wall_clock_pacing=%s)",
            self._coordinator.address,
            char_uuid,
            logged_command,
            response,
            repeat_count,
            repeat_delay_ms,
            wall_clock_pacing,
        )

        caller_frame = inspect.currentframe()
        command_origin = None
        if caller_frame is not None and caller_frame.f_back is not None:
            command_origin = caller_frame.f_back.f_code.co_name

        if command_factory is None and not skip_if_busy:
            self._record_command_trace(
                char_uuid,
                command,
                response=response,
                repeat_count=repeat_count,
                repeat_delay_ms=repeat_delay_ms,
                command_origin=command_origin,
                characteristic=characteristic,
            )

        async def send(client: BleakClient, outbound: bytes) -> None:
            deadline = write_deadline
            if write_timeout is not None:
                timeout_at = asyncio.get_running_loop().time() + write_timeout
                deadline = timeout_at if deadline is None else min(timeout_at, deadline)
            if on_submit is not None:
                on_submit()
            submit_gatt_first_frame()
            write = (
                client.write_gatt_char(
                    characteristic if characteristic is not None else char_uuid,
                    outbound,
                    response=response,
                )
                if write_operation is None
                else write_operation(outbound)
            )
            if deadline is None:
                await write
            else:
                timeout = (
                    gatt_write_deadline(deadline)
                    if deadline == write_deadline
                    else asyncio.timeout_at(deadline)
                )
                async with timeout:
                    await write
            if track_command_write:
                note_frame_written(effective_cancel)
            else:
                note_write_not_counted()
            if on_write is not None:
                on_write()

        for i in range(repeat_count):
            if effective_cancel is not None and effective_cancel.is_set():
                _LOGGER.debug("Command cancelled after %d/%d writes", i, repeat_count)
                note_frame_skipped()
                break

            write_started: float | None = None
            try:
                # Acquire BLE lock for each individual write to prevent conflicts
                # with concurrent position reads during movement
                lane = nullcontext(True) if lane_reserved else self._gatt_write_lane(skip_if_busy)
                async with lane as acquired:
                    if not acquired:
                        return
                    # A read may have held this lane while STOP invalidated the
                    # movement. Do not send a stale write or acknowledge a no-op.
                    if effective_cancel is not None and effective_cancel.is_set():
                        note_frame_skipped()
                        break
                    client = self.client
                    if client is None or not client.is_connected:
                        _LOGGER.debug("Cannot write command: BLE client disconnected during write")
                        if failure is not None:
                            break
                        raise BedNotConnectedError
                    if expected_client is not None and client is not expected_client:
                        if failure is not None:
                            break
                        raise ConnectionError("Command belongs to a previous BLE connection")
                    if wall_clock_pacing:
                        write_started = asyncio.get_running_loop().time()
                    with gatt_frame_admission(effective_cancel, counted=track_command_write):
                        if before_write is not None:
                            try:
                                before_write()
                            except BedNotConnectedError as err:
                                if failure is not None:
                                    raise failure from err
                                raise
                        outbound = command_factory() if command_factory is not None else command
                        if command_factory is not None or skip_if_busy:
                            self._record_command_trace(
                                char_uuid,
                                outbound,
                                response=response,
                                repeat_count=1,
                                repeat_delay_ms=repeat_delay_ms,
                                command_origin=command_origin,
                                characteristic=characteristic,
                            )
                        try:
                            if settle_write:
                                await settled(
                                    send(client, outbound), eager_start=True,
                                    on_cancel=on_settled_write_cancel,
                                )
                            else:
                                await send(client, outbound)
                        except asyncio.CancelledError:
                            # Cancelled mid-write: the repeats after it are unsent.
                            if i < repeat_count - 1:
                                note_frame_skipped()
                            raise
                        except OSError as err:
                            # Backend I/O failures can use OSError instead of BleakError.
                            # Keep the release attempts on the same live client.
                            if not releasing or isinstance(err, TimeoutError):
                                raise
                            if client is not self.client or not client.is_connected:
                                if failure is None:
                                    raise
                                raise failure from err
                            failure = failure or err
            except (BleakError, TimeoutError) as err:
                if isinstance(err, TimeoutError):
                    _LOGGER.debug("Write timed out for %s to %s", logged_command, char_uuid)
                elif log_errors:
                    # The error reaches the caller; its traceback is only for debugging.
                    _LOGGER.warning(
                        "Failed to write command %s to %s: %s",
                        logged_command,
                        char_uuid,
                        err,
                    )
                    _LOGGER.debug("Write failure details", exc_info=True)
                else:
                    _LOGGER.debug(
                        "Suppressed write failure for %s to %s",
                        logged_command,
                        char_uuid,
                        exc_info=True,
                    )
                if not releasing or client is None or not client.is_connected:
                    if failure is None:
                        raise
                    raise failure from err
                failure = failure or err

            if i < repeat_count - 1:
                delay_seconds = repeat_delay_ms / 1000
                if write_started is not None:
                    delay_seconds -= asyncio.get_running_loop().time() - write_started
                if delay_seconds > 0:
                    try:
                        await _wait_for_repeat(delay_seconds, effective_cancel)
                    except asyncio.CancelledError:
                        # A repeat is still pending: part of the command is unsent.
                        note_frame_skipped()
                        raise

        if failure is not None:
            raise failure
