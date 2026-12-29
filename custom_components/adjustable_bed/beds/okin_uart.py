"""Shared single-record Nordic UART sessions and held N-frame delivery."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from math import floor
from typing import TYPE_CHECKING

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

from ..codec import okin_nframe as codec
from ..codec.okin_cb37 import holds_key
from ..command_scheduler import (
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
)
from ..const import NORDIC_UART_WRITE_CHAR_UUID
from ..errors import BedCommandTimedOutError, BedNotConnectedError
from .base import CONTROLLER_GESTURE_RELEASE
from .okin_nframe import OkinNFrameController
from .running_position import RunningPosition
from .uart_roles import gatt_roles

if TYPE_CHECKING:
    from ..command_scheduler import CommandContext
    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic


class _HoldEnded(Exception):
    """The hold deadline passed while waiting for the write lock."""


async def _wait(cancel: asyncio.Event, seconds: float) -> bool:
    """True if cancellation ended the delay."""
    if cancel.is_set():
        return True
    if seconds <= 0:
        return False
    try:
        async with asyncio.timeout(seconds):
            await cancel.wait()
    except TimeoutError:
        return False
    return True


class OkinUartController(RunningPosition, OkinNFrameController):
    """Capture physical handles and keep releases on their originating link.

    Apps provide their own timing, STOP frame and notification interpretation.
    """

    settle_writes = False
    write_timeout: float | None = None
    require_movement_write = False
    require_release_delivery = False
    require_subscription_for_writes = False
    skip_busy_ticks = False
    release_unwritten_hold = False
    release_from_hold_end = False
    respect_lease_deadline = False
    pace_from_submission = False
    refresh_ms = 300
    release_ms = 100
    stop_repeat_ms: int | None = None
    allow_failed_stop_repeat = False
    notify_retry_ms = 1000
    stop_frame = codec.frame40(0)
    interrupt_frame: bytes | None = None

    def _needs_release(self, frame: bytes) -> bool:
        return super()._needs_release(frame) if self.interrupt_frame is None else holds_key(frame)
    tap_frame: bytes | None = None
    """The key explicit Stop uses to interrupt a position before releasing."""
    gatt_error_key = "sleeptime_gatt"

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._write_with_response = False
        self._link: Link | None = None
        self._pending_stop: Link | None = None
        self._pending_stop_frame: bytes | None = None
        self._cleanup_stop: tuple[Link, CommandContext] | None = None
        self._notification_receiver: Callable[[bytes], None] | None = None
        self._subscribed = False

    async def async_validate_linked_readiness(self) -> None:
        self._live()

    def _receive(self, report: codec.MassageReport | codec.ShortAlarmReport | None) -> None:
        """Let the app profile interpret a complete record."""

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        parser = codec.SingleRecordParser()
        return lambda data: self._receive(parser.feed(data))

    @property
    def control_characteristic_uuid(self) -> str:
        return NORDIC_UART_WRITE_CHAR_UUID

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    def _live(self, expected: Link | None = None) -> Link:
        link = expected if expected is not None else self._link
        if link is None or not self._is_current(link):
            raise BedNotConnectedError()
        return link

    def _is_current(self, link: Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError()
        roles = self._gatt_roles(client)
        if roles is None:
            raise BedNotConnectedError(self.gatt_error_key)
        self._link = Link(client, *roles)

    def _gatt_roles(
        self, client: BleakClient
    ) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic] | None:
        return gatt_roles(client.services)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if self._subscribed:
            return
        for attempt in range(2):
            receiver = self._new_notification_receiver()
            self._notification_receiver = receiver

            def receive(
                _sender: BleakGATTCharacteristic,
                data: bytearray,
                receiver: Callable[[bytes], None] = receiver,
            ) -> None:
                if self._notification_receiver is receiver and self._is_current(link):
                    raw = bytes(data)
                    self.forward_raw_notification(link.notify.uuid, raw)
                    receiver(raw)

            try:
                async with self._ble_lock:
                    self._live(link)
                    await link.client.start_notify(link.notify, receive)
                self._live(link)
            except BleakError, TimeoutError:
                if self._notification_receiver is receiver:
                    self._notification_receiver = None
                if attempt:
                    raise
                await asyncio.sleep(self.notify_retry_ms / 1000)
            else:
                self._subscribed = True
                return

    async def stop_notify(self) -> None:
        link, subscribed = self._link, self._subscribed
        self._notification_receiver = None
        self._subscribed = False
        if link is not None and subscribed and link.client.is_connected:
            async with self._ble_lock:
                if self._is_current(link):
                    await link.client.stop_notify(link.notify)

    def on_disconnect(self) -> None:
        self._link = self._pending_stop = None
        self._pending_stop_frame = None
        self._cleanup_stop = None
        self._notification_receiver = None
        self._subscribed = False
        super().on_disconnect()

    async def _write(
        self,
        link: Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: Callable[[], float] | None = None,
        track: bool = True,
        before_send: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        skip_if_busy: bool = False,
    ) -> bool:
        dispatched = False

        def mark_dispatched() -> None:
            nonlocal dispatched
            dispatched = True
            if on_submit is not None:
                on_submit()

        def validate() -> None:
            self._live(link)
            if self.require_subscription_for_writes and not self._subscribed:
                raise BedNotConnectedError()
            if deadline is not None and asyncio.get_running_loop().time() + 1e-9 >= deadline():
                raise _HoldEnded
            if before_send is not None:
                before_send()

        try:
            await self._write_gatt_with_retry(
                link.write.uuid,
                frame,
                cancel_event=cancel,
                response=self._write_with_response,
                characteristic=link.write,
                expected_client=link.client,
                before_write=validate,
                track_command_write=track,
                on_write=on_write,
                settle_write=self.settle_writes,
                write_timeout=self.write_timeout,
                on_submit=mark_dispatched,
                skip_if_busy=skip_if_busy,
            )
        except ConnectionError as error:
            if dispatched:
                raise
            raise BedNotConnectedError() from error
        return dispatched

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 300,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        cancel = cancel_event or self._coordinator.cancel_command
        for index in range(repeat_count):
            if index and await _wait(cancel, repeat_delay_ms / 1000):
                return
            await self._write(link, command, cancel)

    def _stop_delay(self, now: float) -> float:
        return self.release_ms / 1000

    def _refresh_delay(self, now: float, earliest: float) -> float:
        return earliest - now

    def _idle_release_frame(self) -> bytes:
        return self.stop_frame

    async def _stop_link(
        self, link: Link, *, track: bool, on_submit: Callable[[], None] | None = None,
        stop_at: float | None = None,
    ) -> None:
        release = asyncio.Event()
        frame = self._pending_stop_frame if self._pending_stop is link else None
        if frame is None:
            frame = self._idle_release_frame()
        loop = asyncio.get_running_loop()
        repeat_ms = self.stop_repeat_ms
        next_stop = loop.time()
        if repeat_ms is not None and not self.allow_failed_stop_repeat:
            next_stop += repeat_ms / 1000

        def submitted() -> None:
            nonlocal next_stop
            if repeat_ms is not None:
                next_stop = loop.time() + repeat_ms / 1000
            if on_submit is not None:
                on_submit()

        async def attempt(delay: float) -> None:
            while True:
                await asyncio.sleep(max(0, delay))
                self._live(link)
                if await self._write(
                    link, frame, release, track=track, on_submit=submitted,
                    skip_if_busy=self.skip_busy_ticks,
                ):
                    return
                delay = self._stop_delay(loop.time())

        first_sent = False
        try:
            now = loop.time()
            await attempt(self._stop_delay(now) if stop_at is None else stop_at - now)
        except (BleakError, ConnectionError, TimeoutError):
            if repeat_ms is None or (self.allow_failed_stop_repeat and not self._is_current(link)):
                raise
            # A failed submission still leaves the scheduled safety repeat.
        else:
            first_sent = True
        if repeat_ms is not None:
            try:
                await attempt(next_stop - loop.time())
            except (BleakError, ConnectionError, TimeoutError):
                if not (self.allow_failed_stop_repeat and first_sent and self._is_current(link)):
                    raise
        if self._pending_stop is link:
            self._pending_stop = None
            self._pending_stop_frame = None

    async def _release(
        self, link: Link, *, on_submit: Callable[[], None] | None = None,
        stop_at: float | None = None,
    ) -> None:
        if not self._is_current(link):
            if self.require_release_delivery:
                raise BedNotConnectedError()
            return
        try:
            await self._stop_link(link, track=False, on_submit=on_submit, stop_at=stop_at)
        except BedNotConnectedError:
            # The link can drop during the release delay.
            if self.require_release_delivery or self._is_current(link):
                raise
            return
        if self._link is link and (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            self._cleanup_stop = (link, context)

    async def _send_stop(self) -> None:
        link, context = self._live(), current_command_context()
        if self._cleanup_stop is not None and context is not None:
            released_link, owner = self._cleanup_stop
            if (
                released_link is link
                and owner.cleanup_stop_sent
                and any(owner is previous for previous in context.preempted_contexts)
            ):
                owner.cleanup_stop_sent = False
                self._cleanup_stop = None
                note_frame_written(context.cancel_event)
                return
        if not CONTROLLER_GESTURE_RELEASE.get() or self._pending_stop is link:
            self._cleanup_stop = None
            with command_frames_counted():
                await self._stop_link(link, track=True)

    async def stop_all(self) -> None:
        if (interrupt := self.interrupt_frame) is not None:
            link = self._live()

            async def send_interrupt() -> None:
                with command_frames_counted():
                    await self._write(link, interrupt, asyncio.Event())
                if self._pending_stop is link:
                    self._pending_stop = None
                    self._pending_stop_frame = None

            await self._stop_then_interrupt(self._send_stop, send_interrupt)
            return

        tap = self.tap_frame
        if tap is None or not self._position_may_run:
            await self._send_stop()
            return
        # STOP only lets a key go. A motor key ends a position the box runs by itself.
        link = self._live()
        self._cleanup_stop = None
        await self._press_then_stop(
            lambda: self._write(link, tap, asyncio.Event(), track=False), self._send_stop
        )

    async def _held(
        self, frame: bytes, duration_ms: int, *, single: bool = False, max_writes: int | None = None,
        initial_writes: int = 1, release_delay_ms: int = 0, latched: bool = False,
        release_frame: bytes | None = None,
        wait_for_release_after_write: bool = False,
        first_tick_ms: int = 0,
        lead: tuple[bytes, ...] = (),
        save_ms: int | None = None,
    ) -> None:
        """Refresh ``frame`` until the hold ends, then release it.

        ``lead`` holds the frames of the first refreshes, for a key that only
        counts while another one is already down.
        """
        link = self._live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        # After a failed release, clear the same live receiver before moving again.
        if self._pending_stop is link and not cancel.is_set():
            await self._stop_link(link, track=False)
        context = current_command_context() if self.respect_lease_deadline else None
        end_at = (started_at if self.respect_lease_deadline else loop.time()) + duration_ms / 1000

        def deadline() -> float:
            if (
                context is not None
                and context.cancel_event is cancel
                and context.hold_deadline is not None
            ):
                return min(end_at, context.hold_deadline)
            return end_at

        async def wait_for_refresh(when: float) -> bool:
            if not (self.pace_from_submission or latched):
                return await _wait(cancel, min(end_at, when) - loop.time())
            while True:
                if await _wait(cancel, min(deadline(), when) - loop.time()):
                    return True
                # The lease can be renewed while this timer is asleep.
                if loop.time() + 1e-9 >= min(deadline(), when):
                    return False

        attempted = written = released = False
        writes = 0
        submitted = self.release_unwritten_hold and not cancel.is_set()
        submitted_at = started_at

        def mark_attempt() -> None:
            nonlocal attempted
            attempted = True
            self._pending_stop = link
            self._pending_stop_frame = release_frame
            self._cleanup_stop = None

        def mark_submitted() -> None:
            nonlocal submitted_at
            # Lock acquisition can take longer than a refresh interval.
            submitted_at = loop.time()

        def mark_written() -> None:
            nonlocal written
            written = True

        # A timed-out STOP may have reached the receiver. Paired abort must not repeat it.
        def mark_released() -> None:
            nonlocal released
            released = True

        async def release() -> None:
            if not released and (attempted or submitted):
                stop_at = None
                if self.release_from_hold_end:
                    # An outstanding write can settle after the gesture has ended.
                    ended = min(loop.time(), deadline())
                    if (
                        context is not None and context.cancel_event is cancel
                        and context.cancellation_started_at is not None
                    ):
                        ended = min(ended, context.cancellation_started_at)
                    stop_at = ended + self.release_ms / 1000
                if release_delay_ms:
                    await asyncio.sleep(release_delay_ms / 1000)
                await self._release(link, on_submit=mark_released, stop_at=stop_at)
                mark_released()

        if (
            self.paired_abort_requires_registered_stop
            and (context := current_command_context()) is not None
            and context.group_id is not None
        ):
            async def stop_on_original(_operation: CommandContext) -> None:
                await release()

            context.paired_abort_stop = stop_on_original

        async with self.releasing(release):
            with self._save_hold(save_ms):
                now = loop.time()
                first = now + first_tick_ms / 1000
                if await wait_for_refresh(now + self._refresh_delay(now, first)):
                    note_frame_skipped()
                    return
                while not cancel.is_set() and (started := loop.time()) + 1e-9 < deadline():
                    submitted_at = started
                    try:
                        dispatched = await self._write(
                            link, lead[writes] if writes < len(lead) else frame,
                            cancel, deadline=deadline, before_send=mark_attempt,
                            on_write=mark_written, skip_if_busy=self.skip_busy_ticks,
                            on_submit=mark_submitted if self.pace_from_submission else None,
                        )
                    except _HoldEnded:
                        if not self.skip_busy_ticks:
                            note_frame_skipped()
                        break
                    if dispatched:
                        writes += 1
                        if latched:
                            await wait_for_refresh(end_at)
                            break
                        if single or writes == max_writes:
                            if wait_for_release_after_write:
                                while not cancel.is_set() and loop.time() + 1e-9 < deadline():
                                    await _wait(cancel, deadline() - loop.time())
                            break
                        if writes < initial_writes:
                            continue
                    now = loop.time()
                    if await wait_for_refresh(
                        now + self._refresh_delay(now, submitted_at + self.refresh_ms / 1000)
                    ):
                        note_frame_skipped()
                        return

                if self.require_movement_write and not written and not cancel.is_set():
                    note_frame_skipped()
                    raise BedCommandTimedOutError()


class PeriodicOkinUartController(OkinUartController):
    """Dispatch on a session-local clock and skip ticks while the writer is busy."""

    settle_writes = True
    write_timeout = 1.0
    _phase: float = 0

    async def async_discover_capabilities(self) -> None:
        await super().async_discover_capabilities()
        self._phase = asyncio.get_running_loop().time()

    def _tick_delay(self, now: float) -> float:
        interval = self.refresh_ms / 1000
        tick = floor((now - self._phase) / interval + 1e-8) + 1
        return self._phase + tick * interval - now

    def _refresh_delay(self, now: float, earliest: float) -> float:
        return self._tick_delay(now)

    def _stop_delay(self, now: float) -> float:
        return self._tick_delay(now)
