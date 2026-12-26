"""Session admission and command delivery for qualified Jiecang profiles."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...card import memory_card
from ...codec import jiecang as codec
from ...command_scheduler import (
    CommandOutcome,
    admit_frame,
    capture_caller_cancellation,
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...errors import BedModelMismatchError, BedNotConnectedError, invalid
from ...profiles.jiecang import (
    MOTION_NAME_NOTIFY_MS,
    Hold,
    JiecangProfile,
    Layout,
    Schedule,
    Tap,
    memory_command,
    motion_command,
    preset_command,
)
from ..cancellation import cancellable, settled
from ..entity_specs import ControllerButtonSpec, ControllerHoldSpec
from .controller import JiecangProfileController

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection

    from ...command_scheduler import CommandContext
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..entity_specs import MotorControlSpec
    from ..lifecycle import ControllerSession

_GATT_TIMEOUT = 2.0
_STARTUP_TIMEOUT = 4.0
_WRITE_PROPERTIES = {"write", "write-without-response"}
_NOTIFY_PROPERTIES = {"notify", "indicate"}


@dataclass(frozen=True, slots=True)
class Receiver:
    write: BleakGATTCharacteristic
    data: BleakGATTCharacteristic
    name: BleakGATTCharacteristic | None
    transport: codec.TransportKey
    late_name: BleakGATTCharacteristic | None
    earlier_data: tuple[BleakGATTCharacteristic, ...] = ()

    @property
    def data_channels(self) -> tuple[BleakGATTCharacteristic, ...]:
        return (*self.earlier_data, self.data)


def qualify_receiver(
    client: BleakClient, address: str, *, address_error: str, gatt_error: str,
    transports: tuple[codec.TransportKey, ...] = ("g1", "g3"),
) -> Receiver:
    """Qualify the selected address and use the final writer in service order."""
    if not client.is_connected:
        raise BedNotConnectedError()
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError(address_error)

    receivers = ordered_receivers(client.services, transports, gatt_error=gatt_error)
    ready = [receiver for receiver in receivers if receiver.name is not None]
    if not ready:
        raise BedNotConnectedError(gatt_error)
    return replace(
        receivers[-1], name=ready[-1].name,
        late_name=next((receiver.late_name for receiver in receivers if receiver.late_name is not None), None),
        earlier_data=tuple(receiver.data for receiver in receivers[:-1]),
    )


def ordered_receivers(
    services: BleakGATTServiceCollection, transports: tuple[codec.TransportKey, ...], *,
    gatt_error: str, notify_only: bool = False, require_name_notify: bool = True,
) -> tuple[Receiver, ...]:
    """Read complete, service-scoped receiver tuples in discovery order."""
    keys = {route.service_uuid: key for key, route in codec.TRANSPORTS.items()}
    role_owners = {
        uuid: key
        for key, transport in codec.TRANSPORTS.items()
        for uuid in (transport.write_uuid, transport.notify_uuid, transport.name_uuid)
        if uuid is not None
    }
    receivers: dict[codec.TransportKey, Receiver] = {}
    for service in services:
        key = keys.get(service.uuid.lower())
        if any(role_owners.get(char.uuid.lower(), key) != key for char in service.characteristics):
            raise BedNotConnectedError(gatt_error)
        if key is None:
            continue
        if key not in transports or key in receivers:
            raise BedNotConnectedError(gatt_error)
        receiver = receiver_roles(service, key, notify_only=notify_only, require_name_notify=require_name_notify)
        if receiver is None:
            raise BedNotConnectedError(gatt_error)
        receivers[key] = receiver
    return tuple(receivers.values())


def receiver_roles(
    service: BleakGATTService, key: codec.TransportKey, *,
    notify_only: bool = False, require_name_notify: bool = True,
) -> Receiver | None:
    """Resolve a complete tuple from one service without borrowing neighboring roles."""
    route = codec.TRANSPORTS[key]
    roles = {route.write_uuid, route.notify_uuid}
    if route.name_uuid is not None:
        roles.add(route.name_uuid)
    members = [char for char in service.characteristics if char.uuid.lower() in roles]
    by_uuid = {char.uuid.lower(): char for char in members}
    if len(members) != len(roles) or by_uuid.keys() != roles or len({char.handle for char in members}) != len(roles):
        return None
    write, data = by_uuid[route.write_uuid], by_uuid[route.notify_uuid]
    name = by_uuid[route.name_uuid] if route.name_uuid is not None else None
    notify_properties = {"notify"} if notify_only else _NOTIFY_PROPERTIES
    late_name = (
        name if key == "g3" and name is not None and notify_properties.intersection(name.properties)
        else None
    )
    if (
        not _WRITE_PROPERTIES.intersection(write.properties)
        or not notify_properties.intersection(data.properties)
        or (key == "g3" and require_name_notify and late_name is None)
    ):
        return None
    return Receiver(write, data, name, key, late_name)


@dataclass(slots=True)
class _Session:
    client: BleakClient
    services: BleakGATTServiceCollection
    generation: int
    receiver: Receiver
    layout_seen: asyncio.Event = field(default_factory=asyncio.Event)
    subscribed: bool = False
    name_requested: bool = False
    started_at: float | None = None
    """When the startup queries began, on the loop clock."""
    admitted: bool = False
    mismatch: str | None = None
    """Why the bed is not the model chosen in setup, by its own report."""


class QualifiedJiecangController[SessionT: _Session](JiecangProfileController):
    """Admit commands only after this connection's data channel reports layout."""

    address_error: str
    gatt_error: str
    layout_error: str
    readiness_error: str
    data_notify_ms = 0
    """How long the app waits before it subscribes to the data channel."""
    name_notify_ms = MOTION_NAME_NOTIFY_MS
    startup_timeout = _STARTUP_TIMEOUT
    use_android_write_type = False
    tap_to_stop_recall = False

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: JiecangProfile, layout: Layout,
        session_type: type[SessionT],
    ) -> None:
        super().__init__(coordinator, profile, layout)
        self._configured_layout = layout
        if self.tap_to_stop_recall:
            self.position_frames = frozenset(
                preset_command(layout, preset) for preset in codec.PRESET_OPCODES
            ) | frozenset(
                memory_command(profile, slot) for slot in range(1, profile.memory_slots + 1)
            )
            self.motor_frames = frozenset(
                motion_command(profile, layout, axis, up)
                for axis in profile.layouts[layout]
                for up in (True, False)
            )
        self._session_type = session_type
        self._session: SessionT | None = None
        self._layout_verified = False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    def _current(self, session: _Session) -> bool:
        return (
            self._session is session
            and self.client is session.client
            and session.client.is_connected
            and session.client.services is session.services
            and self._coordinator.connection_generation == session.generation
        )

    def _live(self) -> SessionT:
        session = self._session
        if session is None or not session.admitted or not self._current(session):
            note_frame_skipped()
            raise BedNotConnectedError(self.readiness_error)
        self._check_model(session)
        return session

    @staticmethod
    def _check_model(session: _Session) -> None:
        if session.mismatch is not None:
            note_frame_skipped()
            raise BedModelMismatchError(session.mismatch)

    def _select_receiver(self, client: BleakClient) -> Receiver:
        return qualify_receiver(
            client, self._coordinator.address, address_error=self.address_error,
            gatt_error=self.gatt_error, transports=self.profile.transports,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self.data_notify_ms and (self._session is None or not self._current(self._session)):
            if await self._pause(self.data_notify_ms, self._coordinator.cancel_command):
                raise BedNotConnectedError(self.readiness_error)
        async with self._ble_lock:
            if self._session is not None and self._current(self._session):
                return
            client = self.client
            if client is None:
                raise BedNotConnectedError()
            receiver = self._select_receiver(client)
            session = self._session = self._session_type(
                client, client.services, self._coordinator.connection_generation, receiver,
            )
            self._write_uuid = receiver.write.uuid
            channels = receiver.data_channels

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if any(sender is channel for channel in channels) and self._current(session):
                    payload = bytes(data)
                    self.forward_raw_notification(sender.uuid, payload)
                    self._receive_report(session, payload)

            for channel in channels:
                await self._subscribe(session, channel, receive, timeout=_GATT_TIMEOUT)
                if not self._current(session):
                    raise BedNotConnectedError()
            session.subscribed = True

    def _receive_report(self, session: SessionT, payload: bytes) -> None:
        report = codec.parse_notification(
            payload, massage_levels=self.profile.massage_levels, wake_codes=self.profile.wake_codes,
        )
        if report is not None:
            if report.reapply_layout:
                session.layout_seen.set()
            self._on_report(session, report)

    def _receive_name(self, session: SessionT, payload: bytes) -> None:
        """Most profiles use the late name subscription for housekeeping only."""

    def _on_report(self, session: SessionT, report: codec.Notification) -> None:
        """Handle an app-specific report from the selected data channel."""

    async def _finish_queries(self, session: SessionT, cancel: asyncio.Event) -> None:
        """Send what the app schedules after its queries, whether or not the bed is ready."""

    async def _finish_startup(self, session: SessionT, cancel: asyncio.Event) -> None:
        """Finish app-specific startup before the session admits commands."""

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await self.async_resume_session()

    async def async_resume_session(self) -> None:
        session = self._session
        if session is None or not session.subscribed or not self._current(session):
            raise BedNotConnectedError(self.readiness_error)
        if session.admitted:
            return
        if session.started_at is not None:
            raise BedNotConnectedError(self.readiness_error)
        loop = asyncio.get_running_loop()
        start = session.started_at = loop.time()
        # Background startup owns its session even as new controls wait to run.
        context = current_command_context()
        cancel = context.cancel_event if context is not None else asyncio.Event()
        # The shared 8812 endpoint never produces the app's startup event.
        bootstrap = self.profile.bootstrap if session.receiver.name is not None else ()
        try:
            async with asyncio.timeout(self.startup_timeout):
                for offset, command in bootstrap:
                    if await self._pause(offset - (loop.time() - start) * 1000, cancel):
                        raise BedNotConnectedError(self.readiness_error)
                    if not await self._write(session, command, cancel, command_frame=False):
                        raise BedNotConnectedError(self.readiness_error)
                if name := session.receiver.late_name:
                    if await self._pause(self.name_notify_ms - (loop.time() - start) * 1000, cancel):
                        raise BedNotConnectedError(self.readiness_error)
                    await self._subscribe_name(session, name, cancel)
                await self._finish_queries(session, cancel)
                if not session.layout_seen.is_set():
                    await self._wait_for_layout(session, cancel)
                self._check_model(session)
                await self._finish_startup(session, cancel)
        except TimeoutError as error:
            raise BedNotConnectedError(self.readiness_error) from error
        if cancel.is_set() or not self._current(session) or not session.layout_seen.is_set():
            raise BedNotConnectedError(self.readiness_error)
        self._check_model(session)
        session.admitted = True
        # HA can retain this controller for capability checks after disconnect.
        # Every command still needs a live, separately admitted session.
        self._layout_verified = True

    async def _wait_for_layout(self, session: _Session, cancel: asyncio.Event) -> None:
        try:
            await cancellable(session.layout_seen.wait(), cancel)
        except asyncio.CancelledError as error:
            task = asyncio.current_task()
            if cancel.is_set() and (task is None or not task.cancelling()):
                raise BedNotConnectedError(self.readiness_error) from error
            raise

    @staticmethod
    async def _subscribe(
        session: _Session,
        channel: BleakGATTCharacteristic,
        receiver: Callable[[BleakGATTCharacteristic, bytearray], None],
        *,
        timeout: float,
    ) -> None:
        async def subscribe() -> None:
            async with asyncio.timeout(timeout):
                await session.client.start_notify(channel, receiver)

        await settled(subscribe(), eager_start=True)

    async def _subscribe_name(
        self, session: SessionT, name: BleakGATTCharacteristic, cancel: asyncio.Event,
    ) -> None:
        async with self._ble_lock:
            if not self._current(session) or cancel.is_set():
                return
            session.name_requested = True
            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if sender is name and self._current(session):
                    self._receive_name(session, bytes(data))

            try:
                await self._subscribe(session, name, receive, timeout=0.75)
            except (BleakError, TimeoutError):
                pass

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            session = self._session
            if session is None or not self._current(session):
                return
            self.on_disconnect()
            channels = list(session.receiver.data_channels)
            if session.name_requested and session.receiver.late_name is not None:
                channels.append(session.receiver.late_name)
            async def unsubscribe() -> None:
                for channel in channels:
                    if (
                        session.client is not self.client
                        or not session.client.is_connected
                        or session.client.services is not session.services
                        or self._coordinator.connection_generation != session.generation
                    ):
                        return
                    try:
                        async with asyncio.timeout(_GATT_TIMEOUT):
                            await session.client.stop_notify(channel)
                    except (BleakError, TimeoutError):
                        continue

            await settled(unsubscribe(), eager_start=True)

    def on_disconnect(self) -> None:
        self._session = None
        self._write_uuid = ""

    async def _write(
        self,
        session: _Session,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        command_frame: bool = True,
        on_submit: Callable[[], None] | None = None,
        on_written: Callable[[], None] | None = None,
        deadline: float | None = None,
        characteristic: BleakGATTCharacteristic | None = None,
    ) -> bool:
        caller_cancelling = capture_caller_cancellation()
        context = current_command_context()
        async with self._ble_lock:
            if (
                not self._current(session)
                or not session.subscribed
                or cancel.is_set()
                or (deadline is not None and asyncio.get_running_loop().time() >= deadline)
                or (
                    command_frame and (
                        session.mismatch is not None
                        or caller_cancelling()
                        or (context is not None and (
                            not context.active
                            or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                            or (context.hold_deadline is not None and
                                asyncio.get_running_loop().time() >= context.hold_deadline)
                        ))
                    )
                )
            ):
                if command_frame:
                    note_frame_skipped()
                return False

            async def send() -> None:
                char = characteristic if characteristic is not None else session.receiver.write
                response = (
                    "write-without-response" not in char.properties
                    if self.use_android_write_type else "write" in char.properties
                )
                if command_frame:
                    admit_frame(cancel)
                self._record_command_trace(char.uuid, frame, response=response, characteristic=char)
                if on_submit is not None:
                    on_submit()
                if self.tap_to_stop_recall:
                    self._frame_submitted(frame)
                async with asyncio.timeout(_GATT_TIMEOUT):
                    await session.client.write_gatt_char(char, frame, response=response)
                if self.tap_to_stop_recall:
                    self._frame_written(frame)
                if command_frame:
                    note_frame_written(cancel)
                else:
                    note_write_not_counted()
                # Update session state before settled propagates caller cancellation.
                if on_written is not None:
                    on_written()

            await settled(send(), eager_start=True)
            return True

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        session = self._live()
        cancel = self._coordinator.cancel_command if cancel_event is None else cancel_event
        await self._repeat(session, command, repeat_count, repeat_delay_ms, cancel)

    async def _repeat(
        self, session: _Session, frame: bytes, count: int, interval_ms: int, cancel: asyncio.Event,
        *, on_submit: Callable[[float], None] | None = None, deadline: float | None = None,
        on_written: Callable[[], None] | None = None,
    ) -> bool:
        loop = asyncio.get_running_loop()
        last: float | None = None

        def submitted() -> None:
            nonlocal last
            last = loop.time()
            if on_submit is not None:
                on_submit(last)

        for _ in range(count):
            if last is not None:
                next_at = last + interval_ms / 1000
                if deadline is not None:
                    next_at = min(next_at, deadline)
                if await self._pause((next_at - loop.time()) * 1000, cancel):
                    note_frame_skipped()
                    return False
            if not await self._write(
                session, frame, cancel, on_submit=submitted, deadline=deadline, on_written=on_written,
            ):
                return False
        return True

    async def _release(
        self, session: _Session, frame: bytes, when: float, context: CommandContext | None,
    ) -> None:
        async def release() -> None:
            if not self._current(session):
                return
            if (remaining := when - asyncio.get_running_loop().time()) > 0:
                await asyncio.sleep(remaining)
            if await self._write(session, frame, asyncio.Event(), command_frame=False):
                if context is not None:
                    context.cleanup_stop_sent = True

        await settled(release(), eager_start=True)

    async def _release_schedule(
        self, session: _Session, releases: Schedule, start: float, context: CommandContext | None,
    ) -> None:
        if len(releases) == 1:
            (offset, frame), = releases
            await self._release(session, frame, start + offset / 1000, context)
            return

        async def release_all() -> None:
            error: Exception | None = None
            for offset, frame in releases:
                try:
                    await self._release(session, frame, start + offset / 1000, context)
                except (BleakError, TimeoutError, ConnectionError) as failure:
                    error = failure
            if error is not None:
                raise error

        await settled(release_all(), eager_start=True)

    async def stop_all(self) -> None:
        async def release(session: _Session) -> None:
            releases = self.profile.hold.releases
            start = asyncio.get_running_loop().time() - releases[0][0] / 1000
            await self._release_schedule(session, releases, start, None)

        if self.tap_to_stop_recall and self._position_may_run:
            session = self._live()
            axes = self.profile.layouts[self._configured_layout]
            axis = "both_backs" if "both_backs" in axes else "back"
            direction = motion_command(self.profile, self._configured_layout, axis, True)
            await self._press_then_stop(
                lambda: self._write(session, direction, asyncio.Event()),
                lambda: release(session),
                repeat=True,
                interval_s=self.profile.hold.repeat_ms / 1000,
            )
            return
        context = current_command_context()
        if context is None or not any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            await release(self._live())

    def on_gesture_release(self) -> bool:
        return True

    async def _move_axis(
        self, axis: codec.Axis, up: bool, *, duration_ms: int | None = None,
    ) -> None:
        if axis not in self.profile.layouts[self._configured_layout]:
            raise invalid(self.layout_error)
        frame = motion_command(self.profile, self._configured_layout, axis, up)
        await self._hold_frame(frame, self.profile.hold, duration_ms)

    async def _hold_frame(
        self, frame: bytes, hold: Hold, duration_ms: int | None,
        *, on_written: Callable[[], None] | None = None,
    ) -> None:
        """Repeat one frame for a press, a set time or a lease, then always release it."""
        session = self._live()
        loop = asyncio.get_running_loop()
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        leased = self.leased_hold_refreshes(hold.repeat_ms)
        deadline: float | None = None
        if leased is not None:
            count = leased
        elif duration_ms is not None:
            count = (duration_ms + hold.repeat_ms - 1) // hold.repeat_ms
            deadline = loop.time() + duration_ms / 1000
        else:
            count = self._coordinator.motor_pulse_count
        submitted_at: float | None = None

        def mark_submitted(at: float) -> None:
            nonlocal submitted_at
            submitted_at = at

        completed_refresh = False
        try:
            await self._repeat(
                session, frame, count, hold.repeat_ms, cancel,
                on_submit=mark_submitted, deadline=deadline, on_written=on_written,
            )
            if deadline is not None and self._current(session) and session.mismatch is None:
                await self._pause((deadline - loop.time()) * 1000, cancel)
            completed_refresh = True
        finally:
            if submitted_at is not None:
                ended_at = submitted_at
                task = asyncio.current_task()
                if context is not None and context.cancellation_started_at is not None:
                    ended_at = context.cancellation_started_at
                elif context is not None and context.hold_deadline is not None and loop.time() >= context.hold_deadline:
                    ended_at = context.hold_deadline
                elif cancel.is_set() or session.mismatch is not None or (task is not None and task.cancelling()):
                    ended_at = loop.time()
                elif completed_refresh and deadline is not None:
                    ended_at = deadline
                if deadline is not None:
                    ended_at = min(ended_at, deadline)
                release_at = ended_at + hold.releases[0][0] / 1000
                try:
                    if completed_refresh and hold.final_frame and leased is not None and context is not None:
                        await self._final_motion(session, context, frame, release_at)
                finally:
                    await self._release_schedule(session, hold.releases, ended_at, context)

    async def _final_motion(
        self, session: _Session, context: CommandContext, frame: bytes, release_at: float,
    ) -> None:
        task = asyncio.current_task()
        if context.cancel_reason is not CommandOutcome.RELEASED or (task is not None and task.cancelling()):
            return
        # If the in-flight refresh delayed touch-up beyond its cleanup slot,
        # the only frame still due is release.
        with command_frames_counted():
            await self._write(
                session, frame, context.cancel_event_after(context.cancel_generation),
                deadline=release_at,
            )

    async def _tap(self, command: bytes, tap: Tap) -> None:
        await self._tap_with_submit(command, tap)

    async def _tap_with_submit(
        self, command: bytes, tap: Tap, *, on_submit: Callable[[], None] | None = None,
    ) -> None:
        session = self._live()
        cancel = self._coordinator.cancel_command
        submitted_at: float | None = None

        def mark_submitted(at: float) -> None:
            nonlocal submitted_at
            submitted_at = at
            if on_submit is not None:
                on_submit()

        try:
            await self._repeat(
                session, command, tap.repeats, tap.repeat_ms, cancel, on_submit=mark_submitted,
            )
        finally:
            if tap.release is not None and submitted_at is not None:
                await self._release(
                    session, tap.release, submitted_at + tap.release_after_ms / 1000,
                    current_command_context(),
                )

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return self._layout_verified

    @property
    def supports_motor_control(self) -> bool:
        return self._layout_verified

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self._layout_verified:
            return ()
        return tuple(
            replace(spec, stop_scope="side", scheduler_resource="motor:*",
                    timed_move_fn=partial(self._timed_motor, axis))
            for axis, spec in zip(
                self.profile.layouts[self._configured_layout], super().motor_control_specs, strict=True,
            )
        )

    @staticmethod
    async def _timed_motor(axis: codec.Axis, controller: BedController, up: bool, duration_ms: int) -> None:
        if not isinstance(controller, QualifiedJiecangController):
            raise invalid("bed_changed")
        await controller._move_axis(axis, up, duration_ms=duration_ms)

    @property
    def supports_preset_flat(self) -> bool:
        return self._layout_verified

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._layout_verified

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._layout_verified

    @property
    def supports_memory_presets(self) -> bool:
        return self._layout_verified

    @property
    def supports_memory_programming(self) -> bool:
        return self._layout_verified

    @property
    def memory_slot_count(self) -> int:
        return self.profile.memory_slots if self._layout_verified else 0

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        if control != key and control in self.held_control_options:
            return ControllerHoldSpec(control)
        return None

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if not 1 <= duration_ms <= 60_000:
            raise invalid("neomotion_hold_duration")

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        session = self._live()
        save = self.profile.memory_save
        completed = await self._repeat(
            session, memory_command(self.profile, memory_num, save=True),
            save.repeats, save.repeat_ms, self._coordinator.cancel_command,
        )
        if not completed and not self._current(session):
            raise BedNotConnectedError()

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.profile.memory_slots + 1))

    def controller_button_available(self, key: str) -> bool:
        return self._layout_verified

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                key=f"program_memory_{slot}",
                name=f"Save memory {slot}",
                translation_key=f"program_memory_{slot}",
                icon="mdi:content-save",
                press_fn=lambda ctrl: ctrl.program_memory(slot),
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(slot),
                cancel_movement=False,
                requires_confirmation=True,
                enforce_confirmation=True,
                card=memory_card(slot, save=True),
            )

        return tuple(save(slot) for slot in range(1, self.memory_slot_count + 1))


class RenamesOnce[SessionT: _Session](QualifiedJiecangController[SessionT]):
    """Apps that write a new Bluetooth name once and wait for no reply."""

    name_error: str

    @property
    def supports_device_rename(self) -> bool:
        session = self._session
        return session is not None and session.receiver.name is not None and bool(
            _WRITE_PROPERTIES.intersection(session.receiver.name.properties)
        )

    @property
    def device_rename_needs_live_validation(self) -> bool:
        return True

    def validate_device_rename(self, name: str) -> None:
        self._live()
        if not self.supports_device_rename:
            raise self.not_supported("changing the Bluetooth name")
        try:
            self._name_rule.encode(name)
        except ValueError as error:
            raise invalid(self.name_error) from error

    def _name_frame(self, session: SessionT, name: bytes) -> bytes:
        return name

    async def rename_device(self, name: str) -> None:
        self.validate_device_rename(name)
        session = self._live()
        await self._write(
            session, self._name_frame(session, self._name_rule.encode(name)), self._coordinator.cancel_command,
            characteristic=session.receiver.name,
        )

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if not command.startswith(b"\xf1\xf1"):
            return {"redacted": True, "length": len(command), "command": "rename"}
        return super()._format_command_trace_payload(command)
