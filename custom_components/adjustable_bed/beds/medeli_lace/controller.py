"""Direct bed controls for Medeli and Lace Smart Bed."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import Context
from datetime import time
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...address_lock import async_get_connect_lock
from ...alarm import AlarmCapability, AlarmRequest
from ...bluetooth_transport import client_uses_esphome_proxy
from ...card import CARD_MASSAGE
from ...codec import medeli_lace as codec
from ...codec.medeli_lace import Group
from ...command_scheduler import (
    CommandOutcome,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...controller_state import StateKey
from ...errors import BedCommandTimedOutError, BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import medeli_lace as app
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    sleep_night_sensor_spec,
)
from ..proxy_write import esphome_peer, write_proxy_response
from .link import Roles, resolve_roles, subscribe

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

LEG_LEVEL: Final = StateKey[int | None]("medeli_lace_leg_level")
BACK_LEVEL: Final = StateKey[int | None]("lace_back_level")
MODE: Final = StateKey[str | None]("medeli_lace_mode")
WAKE: Final = StateKey[str | None]("medeli_lace_wake_schedule")
SLEEP: Final = StateKey[str | None]("medeli_lace_sleep_schedule")
ANTI_SNORE: Final = StateKey[str | None]("medeli_lace_anti_snore_schedule")
VERSION: Final = StateKey[str | None]("medeli_lace_version")
SNORE_TOTAL: Final = StateKey[int | None]("medeli_lace_snore_minutes")
SNORE_HOURLY: Final = StateKey[tuple[tuple[int, ...], ...] | None]("snore_minutes_by_hour")
REPORT_ACTIVE: Final = StateKey[bool | None]("medeli_lace_report_active")

type ReplyId = int | tuple[Group, int]


async def _preset(controller: BedController, *, preset: app.Preset) -> None:
    await require_controller(controller, MedeliLaceController)._preset(preset)


async def _massage(controller: BedController, level: float, *, back: bool) -> None:
    await require_controller(controller, MedeliLaceController)._massage(level, back=back)


async def _report(controller: BedController, enabled: bool) -> None:
    await require_controller(controller, MedeliLaceController).set_report_updates(enabled)


def _clock_text(hour: int, minute: int) -> str | None:
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


class MedeliLaceController(BedController):
    """Owns timers, acknowledgements and controls for one connection."""

    def __init__(self, coordinator: AdjustableBedCoordinator, *, profile: str) -> None:
        super().__init__(coordinator)
        self.profile = app.PROFILES[profile]
        self._buffer = self.profile.buffer()
        self._link: BleakClient | None = None
        self._roles: Roles | None = None
        self._subscription: asyncio.Event | None = None
        self._subscribed = False
        self._pending: dict[ReplyId, asyncio.Future[bytes]] = {}
        self._retired = asyncio.Event()
        self._moving: asyncio.Event | None = None
        self._heartbeat: asyncio.Task[None] | None = None
        self._report: asyncio.Task[None] | None = None
        self._report_active = False
        self._report_deadline = 0.0
        self._poll_after = 0.0
        self._last_status_poll: float | None = None
        self._status_wake = asyncio.Event()
        self._pause_depth = 0
        self._status_revision = 0
        self._picked_mode: int | None = None
        self._raw_mode: int | None = None
        self._stopped_mode: int | None = None
        self._mode_settle_until = 0.0
        self._mode_reconcile: asyncio.TimerHandle | None = None

    @property
    def execution(self) -> ExecutionCapabilities:
        return self.profile.execution

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        return self._roles.writer.uuid if self._roles is not None else ""

    @property
    def requires_notification_channel(self) -> bool:
        return True

    def _current(self) -> bool:
        return (
            not self._retired.is_set()
            and self._link is not None
            and self.client is self._link
            and self._link.is_connected
        )

    def _receiver(self) -> tuple[BleakClient, Roles]:
        if not self._current() or self._link is None or self._roles is None:
            raise BedNotConnectedError("medeli_lace_receiver")
        return self._link, self._roles

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None:
            raise BedNotConnectedError("medeli_lace_receiver")
        self._roles = resolve_roles(client, session.address, self.profile)
        self._link = client
        await session.async_start_notify()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await self._subscribe(self.profile.notify_attempts)

    async def _subscribe(self, attempts: int, *, only_when_unpaused: bool = False) -> None:
        if self._subscription is not None or (only_when_unpaused and self._pause_depth):
            return
        client, roles = self._receiver()
        subscription = self._subscription = asyncio.Event()

        def is_current() -> bool:
            return self._subscription is subscription and self._current() and self._link is client

        try:
            subscribed = await subscribe(
                client,
                roles,
                self.profile,
                self._receive,
                attempts=attempts,
                is_current=is_current,
            )
            if is_current():
                self._subscribed = subscribed
        finally:
            if self._subscription is subscription and not self._subscribed:
                self._retire_notifications()
            else:
                subscription.set()

    def _retire_notifications(self) -> None:
        subscription, self._subscription = self._subscription, None
        self._subscribed = False
        self._buffer.clear()
        self._reset_report()
        if subscription is not None:
            subscription.set()

    async def stop_notify(self) -> None:
        subscribed = self._subscribed
        self._retire_notifications()
        if subscribed and self._current():
            client, roles = self._receiver()
            if roles.notify is not None:
                await client.stop_notify(roles.notify)

    async def async_after_connect(self, session: ControllerSession) -> None:
        # Keep the startup clock writes, version requests and Lace's motor query on
        # this connection, without moving anything or changing the saved layout.
        _, roles = self._receiver()
        if roles.without_response:
            async with asyncio.TaskGroup() as startup:
                startup.create_task(self._sync_clock(counted=False))
                startup.create_task(self._poll_status(startup=True))
                startup.create_task(self._query_version())
                if self.profile.runtime_motor_query:
                    startup.create_task(self._query(Group.MOTORS))
            self._start_heartbeat()
        else:
            # Reserve response writes as the task that still owns the address.
            await self._sync_clock(counted=False)
        self.forward_controller_state_update(REPORT_ACTIVE, False)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        # Device firmware uses the app's notification query.
        return True

    def _start_heartbeat(self) -> None:
        if self._heartbeat is None and self._current():
            last_poll = self._last_status_poll
            if last_poll is None:
                last_poll = asyncio.get_running_loop().time()
            self._poll_after = max(self._poll_after, last_poll + app.HEARTBEAT)
            self._heartbeat = asyncio.create_task(
                self._heartbeat_loop(),
                name="Adjustable bed status",
                context=Context(),
            )

    async def async_resume_session(self) -> None:
        if self._roles is not None and self._roles.without_response:
            self._start_heartbeat()

    def on_disconnect(self) -> None:
        self._retired.set()
        self._roles = None
        if self._report_active:
            self.forward_controller_state_update(REPORT_ACTIVE, False)
        self._report_active = False
        self._retire_notifications()
        if self._moving is not None:
            self._moving.set()
        for task in (self._heartbeat, self._report):
            if task is not None:
                task.cancel()
        self._cancel_mode_reconcile()
        for pending in self._pending.values():
            pending.cancel()

    async def stop_keepalive(self) -> None:
        tasks = tuple(task for task in (self._heartbeat, self._report) if task is not None)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._heartbeat = self._report = None

    async def _write(
        self,
        frame: bytes,
        *,
        forced: bool = False,
        counted: bool = True,
        cancel: asyncio.Event | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        paused_until: float | None = None,
        motion_ended: Callable[[], bool] | None = None,
    ) -> None:
        client, roles = self._receiver()
        command = current_command_context() if counted else None
        if forced and not roles.without_response:
            if counted:
                note_frame_skipped()
            raise invalid("medeli_lace_write_mode")

        def guard() -> None:
            caller_is_cancelling = command.caller_is_cancelling if command is not None else None
            if (
                (counted and self._coordinator.cancel_command.is_set())
                or (caller_is_cancelling is not None and caller_is_cancelling())
                or (motion_ended is not None and motion_ended())
            ):
                note_frame_skipped()
                raise asyncio.CancelledError
            if not self._current():
                raise BedNotConnectedError("medeli_lace_receiver")

        def submitted() -> None:
            guard()
            if paused_until is not None:
                self._defer_status(paused_until)
            if on_submit is not None:
                on_submit()

        write_operation = None
        if not roles.without_response and client_uses_esphome_proxy(client):
            address = self._coordinator.address
            proxy = esphome_peer(client, address)
            if proxy is None:
                raise BedNotConnectedError("medeli_lace_receiver")
            lock = async_get_connect_lock(self._coordinator.hass, address)
            owner = asyncio.current_task()

            async def write_on_proxy(outbound: bytes) -> None:
                await write_proxy_response(
                    client,
                    proxy,
                    lock,
                    roles.writer,
                    outbound,
                    asyncio.get_running_loop().time() + app.QUERY_TIMEOUT,
                    admit=guard,
                    on_submit=submitted,
                    owner=owner,
                    error_key="medeli_lace_write_unconfirmed",
                )

            write_operation = write_on_proxy

        await self._write_gatt_with_retry(
            roles.writer.uuid,
            frame,
            characteristic=roles.writer,
            expected_client=client,
            response=not roles.without_response,
            cancel_event=cancel,
            before_write=guard,
            on_submit=submitted if write_operation is None else None,
            on_write=on_write,
            write_timeout=app.QUERY_TIMEOUT if write_operation is None else None,
            write_operation=write_operation,
            track_command_write=counted,
            settle_write=True,
        )

    @contextmanager
    def _pause_status(self) -> Generator[None]:
        self._pause_depth += 1
        try:
            yield
        finally:
            self._pause_depth -= 1
            self._defer_status(app.ACTION_RESUME)

    def _defer_status(self, delay: float) -> None:
        self._poll_after = asyncio.get_running_loop().time() + delay
        self._status_wake.set()

    async def _poll_status(self, *, startup: bool = False) -> None:
        if self.profile.notify_attempts > 1 and not self._subscribed:
            async with asyncio.TaskGroup() as poll:
                poll.create_task(self._subscribe(1, only_when_unpaused=not startup))
                poll.create_task(self._query(Group.STATUS))
        else:
            await self._query(Group.STATUS)

    async def _heartbeat_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while self._current():
            self._status_wake.clear()
            now = loop.time()
            if self._report_deadline and now >= self._report_deadline:
                self._reset_report()
            remaining = max(self._poll_after, self._report_deadline) - now
            if self._pause_depth or self._moving is not None:
                remaining = max(remaining, app.ACTION_RESUME)
            if remaining > 0:
                try:
                    await asyncio.wait_for(self._status_wake.wait(), remaining)
                except TimeoutError:
                    pass
                continue
            previous_poll = self._last_status_poll
            try:
                await self._poll_status()
            except* BleakError, TimeoutError, OSError:
                # A dropped connection retires this loop; a transient poll can
                # try again at its next normal interval.
                pass
            if not self._status_wake.is_set():
                last_poll = self._last_status_poll
                self._poll_after = (
                    last_poll
                    if last_poll is not None and last_poll != previous_poll
                    else loop.time()
                ) + app.HEARTBEAT

    def _mark_status_poll(self) -> None:
        self._last_status_poll = asyncio.get_running_loop().time()

    async def _query(
        self,
        group: Group,
        *,
        counted: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        await self._write(
            codec.query(group),
            forced=group in self.profile.forced_queries,
            cancel=None if counted else self._retired,
            counted=counted,
            on_submit=self._mark_status_poll if group is Group.STATUS else on_submit,
        )

    async def _query_version(self) -> None:
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        for attempt in range(app.VERSION_WRITES):
            await asyncio.sleep(max(0, started_at + attempt * app.ECHO_TIMEOUT - loop.time()))
            await self._query(Group.VERSION)

    async def _request(
        self,
        reply_id: ReplyId,
        frame: bytes,
        *,
        attempts: int,
        timeout: float,
        on_write: Callable[[], None] | None = None,
        retry_write_errors: bool = False,
    ) -> int | None:
        """Return the status revision at submission of the acknowledged write."""
        # The command scheduler owns the operation across all attempts.
        # Register at submission so a reply received while waiting for GATT
        # cannot acknowledge a command that has yet to write.
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        link, _ = self._receiver()

        def written() -> None:
            nonlocal on_write
            if on_write is not None:
                # One preset selection per user request, even across retries.
                on_write()
                on_write = None

        for attempt in range(attempts):
            if cancel.is_set() or self._retired.is_set():
                note_frame_skipped()
                raise asyncio.CancelledError
            if self._link is not link:
                raise BedNotConnectedError("medeli_lace_receiver")
            waiting: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
            revision = None

            def submitted(waiting: asyncio.Future[bytes] = waiting) -> None:
                nonlocal revision
                revision = self._status_revision
                self._buffer.mark_submission()
                self._pending[reply_id] = waiting

            async def receive(waiting: asyncio.Future[bytes] = waiting) -> bytes:
                async with asyncio.timeout(timeout):
                    return await waiting

            try:
                try:
                    await self._write(frame, on_submit=submitted, on_write=written)
                except BedNotConnectedError:
                    # A rejected proxy reservation or a lost receiver must
                    # never lead to another submission on a different link.
                    raise
                except (BleakError, OSError):
                    if (
                        not retry_write_errors
                        or attempt + 1 == attempts
                        or not self._current()
                        or (
                            revision is not None
                            and context is not None
                            and context.cancel_reason is CommandOutcome.STOPPED
                        )
                    ):
                        raise
                    continue
                try:
                    await cancellable(receive(), cancel)
                except TimeoutError:
                    if not self._current():
                        raise BedNotConnectedError("medeli_lace_receiver") from None
                else:
                    if not self._current() or self._link is not link:
                        raise BedNotConnectedError("medeli_lace_receiver")
                    return revision
            finally:
                if self._pending.get(reply_id) is waiting:
                    del self._pending[reply_id]
                waiting.cancel()
        return None

    async def _send_key(
        self,
        value: int,
        *,
        on_write: Callable[[], None] | None = None,
    ) -> int | None:
        frame = codec.key(value)
        with self._pause_status():
            # Apply any reports buffered by an ongoing registration before
            # submitting the key. Keep the GATT lane free while waiting.
            cancel = self._coordinator.cancel_command
            try:
                while (subscription := self._subscription) is not None and not subscription.is_set():
                    await cancellable(subscription.wait(), cancel)
            except asyncio.CancelledError:
                note_frame_skipped()
                raise
            if not self._subscribed and not self.profile.retry_unconfirmed_keys:
                await self._write(frame, on_write=on_write)
                return None
            return await self._request(
                (Group.KEY, value),
                frame,
                attempts=self.profile.key_attempts,
                timeout=app.ECHO_TIMEOUT,
                on_write=on_write,
                retry_write_errors=self.profile.retry_unconfirmed_keys,
            )

    def _receive(self, sender: BleakGATTCharacteristic, payload: bytes, initial: bool) -> None:
        self.forward_raw_notification(sender.uuid, payload, log_payload=False)
        for frame in self._buffer.push(payload):
            if (reply := codec.reply(frame.data)) is not None:
                self._handle_reply(
                    reply,
                    can_acknowledge=not initial and not frame.began_before_submission,
                    report_current=not initial and frame.began_after_report_query,
                )
        if initial:
            self._buffer.mark_prior_bytes()

    def _handle_reply(
        self, reply: codec.Reply, *, can_acknowledge: bool, report_current: bool
    ) -> None:
        group, payload = reply.group, reply.payload
        if group == Group.STATUS:
            if len(payload) >= self.profile.status_minimum:
                self._status((payload + bytes(12))[:12])
        elif group == Group.VERSION:
            if len(payload) >= 2:
                self.forward_controller_state_update(VERSION, f"{payload[0]}.{payload[1]}")
        elif group == Group.SNORE_HISTORY:
            if (
                self._report_active
                and report_current
                and len(payload) >= self.profile.snore_minimum
            ):
                if self._report_deadline:
                    self._report_deadline = 0.0
                    self._status_wake.set()
                by_hour = codec.snore_minutes(payload)
                self.forward_controller_state_updates(
                    SNORE_TOTAL(sum(map(len, by_hour))), SNORE_HOURLY(by_hour)
                )
        elif can_acknowledge:
            if group in codec.SCHEDULES:
                self._acknowledge(group, payload)
            elif group != Group.MOTORS and payload:
                self._acknowledge((Group.KEY, payload[0]), payload)

    def _acknowledge(self, reply_id: ReplyId, payload: bytes) -> None:
        if (reply := self._pending.get(reply_id)) is not None and not reply.done():
            reply.set_result(payload)

    def _status(self, payload: bytes) -> None:
        mode, flags, wh, wm, sh, sm, ah, am, bh, bm, sensitivity, level = payload
        self._status_revision += 1
        start, end = _clock_text(ah, am), _clock_text(bh, bm)
        wake, sleep = _clock_text(wh, wm), _clock_text(sh, sm)
        sensitivity_name = next(
            (name for name, code in app.SENSITIVITY.items() if code == sensitivity), None
        )
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(bool(flags & 1)),
            WAKE(wake if flags & 2 else "off"),
            SLEEP(sleep if flags & 4 else "off"),
            ANTI_SNORE(
                f"{start}–{end} ({sensitivity_name})"
                if flags & 8 and start and end and sensitivity_name
                else None
                if flags & 8
                else "off"
            ),
            LEG_LEVEL(
                0
                if self.profile.leg_massage_power_flag and not flags & 16
                else level
                if level in range(4)
                else None
            ),
        )
        if not self.profile.medeli_mode_selection:
            self._show_mode(mode)
            return
        previous, self._raw_mode = self._raw_mode, mode
        if previous is None or previous == mode:
            return
        self._cancel_mode_reconcile()
        loop = asyncio.get_running_loop()
        self._mode_reconcile = loop.call_at(
            max(loop.time(), self._mode_settle_until), self._reconcile_mode
        )

    def _show_mode(self, key: int) -> None:
        mode = next((item.label for item in self.profile.presets if item.key == key), None)
        self.forward_controller_state_update(MODE, mode)

    def _cancel_mode_reconcile(self) -> None:
        if self._mode_reconcile is not None:
            self._mode_reconcile.cancel()
            self._mode_reconcile = None

    def _reconcile_mode(self) -> None:
        self._mode_reconcile = None
        if not self._current() or self._raw_mode is None or self._raw_mode == self._stopped_mode:
            return
        self._picked_mode = self._raw_mode
        self._show_mode(self._raw_mode)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    @property
    def has_lumbar_support(self) -> bool:
        return self._coordinator.motor_count == 3

    @property
    def _axes(self) -> tuple[str, ...]:
        return ("back", "legs", "lumbar") if self.has_lumbar_support else ("back", "legs")

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(f"{axis}_{direction}" for axis in self._axes for direction in ("up", "down"))

    @property
    def timed_move_owns_release(self) -> bool:
        return True

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        axis, direction = control.rsplit("_", 1)
        await self._move(app.MOTORS[axis][direction == "down"], self.leased_hold_ms(duration_ms))

    async def _move(self, key: int, duration_ms: int = 0) -> None:
        await self.stop_all()
        link, _ = self._receiver()
        motion = self._moving = asyncio.Event()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        caller_is_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        start = loop.time()
        duration = duration_ms / 1000
        deadline = start + duration
        frame = codec.key(key)
        last_failure: BleakError | OSError | None = None
        frame_written = False

        def mark_written() -> None:
            nonlocal frame_written
            frame_written = True

        def ended() -> bool:
            lease_deadline = context.hold_deadline if context is not None else None
            return (
                motion.is_set()
                or cancel.is_set()
                or caller_is_cancelling()
                or self._link is not link
                or (lease_deadline is not None and loop.time() >= lease_deadline)
                or (duration > app.REFRESH and loop.time() >= deadline)
            )

        async def refresh() -> None:
            nonlocal last_failure
            next_write = start + min(app.REFRESH, duration)
            refresh_index = 1
            submitted_at: float | None = None

            def remember_submission() -> None:
                nonlocal submitted_at
                submitted_at = loop.time()

            while True:
                await asyncio.sleep(max(0, next_write - loop.time()))
                if ended():
                    note_frame_skipped()
                    return
                submitted_at = None
                try:
                    await self._write(
                        frame,
                        forced=True,
                        on_submit=remember_submission,
                        on_write=mark_written,
                        paused_until=app.MOVEMENT_RESUME,
                        motion_ended=ended,
                    )
                except (BleakError, OSError) as err:
                    if not self.profile.continue_after_motion_write_error:
                        raise
                    # Expiry can cancel the wait while this write settles.
                    last_failure = err
                    # Only a submitted tick on the live link can leave the next
                    # scheduled tick in place.
                    if (
                        isinstance(err, ConnectionError)
                        or submitted_at is None
                        or not self._current()
                        or self._link is not link
                    ):
                        raise
                if submitted_at is None:
                    return
                refresh_index += 1
                next_write = max(start + refresh_index * app.REFRESH, submitted_at + app.REFRESH)
                if not duration or next_write >= deadline:
                    return

        async def run() -> None:
            await cancellable(refresh(), motion)

        try:
            await cancellable(run(), cancel)
        except asyncio.CancelledError:
            if (
                context is not None
                and context.cancel_reason is CommandOutcome.EXPIRED
                and not caller_is_cancelling()
                and not frame_written
                and last_failure is not None
            ):
                raise last_failure from None
            raise
        else:
            if last_failure is not None and not frame_written:
                raise last_failure
        finally:
            motion.set()
            if self._moving is motion:
                self._moving = None

    async def stop_all(self) -> None:
        if self._moving is not None:
            self._moving.set()

    move_back_stop = move_legs_stop = move_lumbar_stop = stop_all

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", 0)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", 0)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", 0)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", 0)

    async def move_lumbar_up(self) -> None:
        await self.hold_control("lumbar_up", 0)

    async def move_lumbar_down(self) -> None:
        await self.hold_control("lumbar_down", 0)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(axis: str) -> MotorControlSpec:
            up, down = f"{axis}_up", f"{axis}_down"
            return MotorControlSpec(
                axis,
                "head" if axis == "back" else axis,
                lambda ctrl: ctrl.hold_control(up, 0),
                lambda ctrl: ctrl.hold_control(down, 0),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=100),
            )

        return tuple(spec(axis) for axis in self._axes)

    async def move_head_up(self) -> None:
        raise self.not_supported("independent head movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("independent foot movement")

    move_head_down = move_head_up
    move_feet_down = move_feet_up
    move_head_stop = move_feet_stop = stop_all

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory recall")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory programming")

    @property
    def supports_preset_flat(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    async def preset_flat(self) -> None:
        await self._preset_by_name("flat")

    async def preset_zero_g(self) -> None:
        await self._preset_by_name("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset_by_name("anti_snore")

    async def preset_tv(self) -> None:
        await self._preset_by_name("tv")

    async def _preset_by_name(self, name: str) -> None:
        await self._preset(next(item for item in self.profile.presets if item.name == name))

    async def _preset(self, preset: app.Preset) -> None:
        key = preset.key
        on_write = partial(self._select_mode, key) if self.profile.medeli_mode_selection else None
        await self._send_key(key, on_write=on_write)

    def _select_mode(self, key: int) -> None:
        if not self._current():
            return
        self._cancel_mode_reconcile()
        self._mode_settle_until = asyncio.get_running_loop().time() + app.MODE_SETTLE
        if self._picked_mode == key:
            self._stopped_mode = key
        else:
            self._stopped_mode = None
            self._picked_mode = key
            self._show_mode(key)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            button
            for preset in self.profile.presets
            if preset.name not in {"flat", "zero_g", "anti_snore", "tv"}
            if (
                button := catalog_button(
                    preset.name,
                    preset.label,
                    partial(_preset, preset=preset),
                    kind=Kind.PRESET,
                )
            )
            is not None
        )

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    async def lights_on(self) -> None:
        await self._light(True)

    async def lights_off(self) -> None:
        await self._light(False)

    async def _light(self, on: bool) -> None:
        revision = await self._send_key(app.LIGHT[on])
        # Medeli only applies a light echo to an existing status report.
        if (
            self.profile.light_updates_on_echo
            and self._status_revision > 0
            and self._status_revision == revision
        ):
            self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, on)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs = (
            ControllerNumberSpec(
                "leg_massage_level",
                "medeli_lace_leg_massage",
                LEG_LEVEL,
                0,
                3,
                1,
                partial(_massage, back=False),
                card=CARD_MASSAGE,
            ),
        )
        if self.profile.cue_presets:
            specs += (
                ControllerNumberSpec(
                    "back_massage_level",
                    "lace_back_massage",
                    BACK_LEVEL,
                    0,
                    3,
                    1,
                    partial(_massage, back=True),
                    assumed_state=True,
                    card=CARD_MASSAGE,
                ),
            )
        return specs

    async def _massage(self, level: float, *, back: bool) -> None:
        if level not in range(4) or back and not self.profile.cue_presets:
            raise self.not_supported("massage level")
        value = int(level)
        if back:
            with self.sent_state(BACK_LEVEL(value), is_current=self._current):
                await self._send_key(app.BACK_LEVELS[value])
        else:
            await self._send_key(app.LEG_LEVELS[value])

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self._sync_clock(counted=True)

    async def _sync_clock(self, *, counted: bool) -> None:
        with self._pause_status():
            for attempt in range(app.CLOCK_WRITES):
                if attempt:
                    await asyncio.sleep(app.REFRESH)
                await self._write(
                    codec.clock(dt_util.now()),
                    counted=counted,
                    cancel=None if counted else self._retired,
                )

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=("wake_up", "flat"), writes_disabled_schedule=True, live_check=True
        )

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.require_schedule_feedback()

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        group = Group.SLEEP if alarm.wake_action == "flat" else Group.WAKE
        await self._schedule(
            group, codec.schedule(group, alarm.enabled, time(alarm.hour, alarm.minute))
        )

    async def set_anti_snore(self, enabled: bool, start: time, end: time, sensitivity: str) -> None:
        await self._schedule(
            Group.ANTI_SNORE,
            codec.anti_snore(enabled, start, end, app.SENSITIVITY[sensitivity]),
        )

    def require_schedule_feedback(self) -> None:
        self._receiver()
        if not self._subscribed:
            raise BedNotConnectedError("medeli_lace_notifications")

    async def _schedule(self, group: Group, frame: bytes) -> None:
        self.require_schedule_feedback()
        with self._pause_status():
            revision = await self._request(group, frame, attempts=1, timeout=app.QUERY_TIMEOUT)
            if revision is None:
                raise BedCommandTimedOutError

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = (
            ("bed_mode", MODE, "mdi:bed"),
            ("wake_schedule", WAKE, "mdi:alarm"),
            ("sleep_schedule", SLEEP, "mdi:sleep"),
            ("anti_snore_schedule", ANTI_SNORE, "mdi:clock-outline"),
            ("bed_firmware", VERSION, "mdi:chip"),
        )
        return (
            *(
                ControllerStateSensorSpec(f"medeli_lace_{key}", f"medeli_lace_{key}", state, icon)
                for key, state, icon in specs
            ),
            sleep_night_sensor_spec(
                "snoring_minutes",
                "medeli_lace_snore_minutes",
                SNORE_TOTAL,
                attribute_keys=(SNORE_HOURLY,),
                enabled=False,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                "medeli_lace_report",
                "medeli_lace_report",
                _report,
                REPORT_ACTIVE,
                icon="mdi:sleep",
                cancel_running=False,
            ),
        )

    def _report_submitted(self) -> None:
        # HA keeps the controls available while history is enabled. Give the
        # fragmented reply exclusive polling time only until it arrives or expires.
        self._buffer.mark_report_query()
        self._report_deadline = asyncio.get_running_loop().time() + app.QUERY_TIMEOUT

    def _reset_report(self) -> None:
        self._report_deadline = 0.0
        self._buffer.reset_report()

    async def set_report_updates(self, enabled: bool) -> None:
        if not enabled:
            if (report := self._report) is not None:
                report.cancel()
                await asyncio.gather(report, return_exceptions=True)
                if self._report is report:
                    # Cancellation before the task starts skips its finally block.
                    self._finish_report()
            return
        if self._report_active:
            return
        _, roles = self._receiver()
        if not self._subscribed:
            raise BedNotConnectedError("medeli_lace_notifications")
        if Group.SNORE_HISTORY in self.profile.forced_queries and not roles.without_response:
            raise invalid("medeli_lace_write_mode")
        self._reset_report()
        self._report_active = True

        async def first_query() -> None:
            await asyncio.sleep(app.REPORT_START)
            await self._query(
                Group.SNORE_HISTORY,
                counted=True,
                on_submit=self._report_submitted,
            )

        try:
            with self._pause_status():
                await cancellable(first_query(), self._coordinator.cancel_command)
        except BaseException:
            self._reset_report()
            raise
        finally:
            self._report_active = False
        self._receiver()
        self._report = asyncio.create_task(
            self._report_loop(),
            name="Adjustable bed snore report",
            context=Context(),
        )
        self._report_active = True
        self.forward_controller_state_update(REPORT_ACTIVE, True)

    async def _report_loop(self) -> None:
        try:
            while self._current():
                await asyncio.sleep(app.REPORT_INTERVAL)
                if self._moving is None and not self._pause_depth:
                    await self._query(Group.SNORE_HISTORY, on_submit=self._report_submitted)
        except BleakError, TimeoutError, OSError:
            pass
        finally:
            self._finish_report()

    def _finish_report(self) -> None:
        self._report = None
        self._report_active = False
        self._reset_report()
        if self._current():
            self.forward_controller_state_update(REPORT_ACTIVE, False)
            self._defer_status(0)
