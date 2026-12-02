"""Duroflex Wave Standard on an isolated Jiecang G1 or G3 receiver."""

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
    capture_caller_cancellation,
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    DUROFLEX_NAME_NOTIFY_MS,
    DUROFLEX_STANDARD,
    DUROFLEX_WAVE,
    Tap,
    memory_command,
    motion_command,
)
from ..cancellation import cancellable, settled
from ..entity_specs import ControllerButtonSpec
from .controller import JiecangProfileController

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...command_scheduler import CommandContext
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..builder import BuildContext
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
    late_name: BleakGATTCharacteristic | None


def select_receiver(client: BleakClient, address: str, variant: str | None) -> Receiver:
    """Qualify the selected address's exact, unambiguous service-scoped roles."""
    if variant != DUROFLEX_STANDARD:
        raise BedNotConnectedError("duroflex_layout")
    if not client.is_connected:
        raise BedNotConnectedError()
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("duroflex_address")

    routes = {route.service_uuid: route for route in codec.TRANSPORTS.values()}
    services = list(client.services)
    candidates = [service for service in services if service.uuid.lower() in routes]
    if len(candidates) != 1:
        raise BedNotConnectedError("duroflex_gatt")

    (service,) = candidates
    route = routes[service.uuid.lower()]
    if route.name_uuid is None:
        raise BedNotConnectedError("duroflex_gatt")
    roles = {route.write_uuid, route.notify_uuid, route.name_uuid}
    known_roles = {
        uuid
        for transport in routes.values()
        for uuid in (transport.write_uuid, transport.notify_uuid, transport.name_uuid)
    }
    members: dict[str, BleakGATTCharacteristic] = {}
    for owner in services:
        for char in owner.characteristics:
            uuid = char.uuid.lower()
            if uuid in known_roles:
                if owner is not service or uuid not in roles or uuid in members:
                    raise BedNotConnectedError("duroflex_gatt")
                members[uuid] = char
    if members.keys() != roles or len({char.handle for char in members.values()}) != 3:
        raise BedNotConnectedError("duroflex_gatt")

    write, data, name = (members[uuid] for uuid in (route.write_uuid, route.notify_uuid, route.name_uuid))
    late_name = name if route is codec.TRANSPORTS["g3"] else None
    if (
        not _WRITE_PROPERTIES.intersection(write.properties)
        or not _NOTIFY_PROPERTIES.intersection(data.properties)
        or (late_name is not None and not _NOTIFY_PROPERTIES.intersection(late_name.properties))
    ):
        raise BedNotConnectedError("duroflex_gatt")
    return Receiver(write, data, late_name)


@dataclass(slots=True)
class _Session:
    client: BleakClient
    generation: int
    receiver: Receiver
    layout_seen: asyncio.Event = field(default_factory=asyncio.Event)
    subscribed: bool = False
    name_requested: bool = False
    bootstrap_started: bool = False
    admitted: bool = False


class DuroflexWaveController(JiecangProfileController):
    """Admit commands only after this connection's data channel reports layout."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, DUROFLEX_WAVE, DUROFLEX_STANDARD)
        self._session: _Session | None = None
        self._standard_verified = False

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
            and self._coordinator.connection_generation == session.generation
        )

    def _live(self) -> _Session:
        session = self._session
        if session is None or not session.admitted or not self._current(session):
            raise BedNotConnectedError("duroflex_layout_report")
        return session

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self._ble_lock:
            if self._session is not None and self._current(self._session):
                return
            client = self.client
            if client is None:
                raise BedNotConnectedError()
            receiver = select_receiver(client, self._coordinator.address, DUROFLEX_STANDARD)
            session = self._session = _Session(client, self._coordinator.connection_generation, receiver)
            self._write_uuid = receiver.write.uuid

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if sender is receiver.data and self._current(session):
                    payload = bytes(data)
                    self.forward_raw_notification(sender.uuid, payload)
                    report = codec.parse_notification(payload, massage_levels=())
                    if report is not None and report.reapply_layout:
                        session.layout_seen.set()

            await self._subscribe(session, receiver.data, receive, timeout=_GATT_TIMEOUT)
            if not self._current(session):
                raise BedNotConnectedError()
            session.subscribed = True

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await self.async_resume_session()

    async def async_resume_session(self) -> None:
        session = self._session
        if session is None or not session.subscribed or not self._current(session):
            raise BedNotConnectedError("duroflex_layout_report")
        if session.admitted:
            return
        if session.bootstrap_started:
            raise BedNotConnectedError("duroflex_layout_report")
        session.bootstrap_started = True

        loop = asyncio.get_running_loop()
        start = loop.time()
        # Background startup owns its session even as new controls wait to run.
        context = current_command_context()
        cancel = context.cancel_event if context is not None else asyncio.Event()
        try:
            async with asyncio.timeout(_STARTUP_TIMEOUT):
                for offset, command in self.profile.bootstrap:
                    if await self._pause(offset - (loop.time() - start) * 1000, cancel):
                        raise BedNotConnectedError("duroflex_layout_report")
                    if not await self._write(session, command, cancel, command_frame=False):
                        raise BedNotConnectedError("duroflex_layout_report")
                if name := session.receiver.late_name:
                    if await self._pause(DUROFLEX_NAME_NOTIFY_MS - (loop.time() - start) * 1000, cancel):
                        raise BedNotConnectedError("duroflex_layout_report")
                    await self._subscribe_name(session, name, cancel)
                if not session.layout_seen.is_set():
                    await self._wait_for_layout(session, cancel)
        except TimeoutError as error:
            raise BedNotConnectedError("duroflex_layout_report") from error
        if cancel.is_set() or not self._current(session) or not session.layout_seen.is_set():
            raise BedNotConnectedError("duroflex_layout_report")
        session.admitted = True
        # HA can retain this controller for capability checks after disconnect.
        # Every command still needs a live, separately admitted session.
        self._standard_verified = True

    @staticmethod
    async def _wait_for_layout(session: _Session, cancel: asyncio.Event) -> None:
        try:
            await cancellable(session.layout_seen.wait(), cancel)
        except asyncio.CancelledError as error:
            task = asyncio.current_task()
            if cancel.is_set() and (task is None or not task.cancelling()):
                raise BedNotConnectedError("duroflex_layout_report") from error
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
        self, session: _Session, name: BleakGATTCharacteristic, cancel: asyncio.Event,
    ) -> None:
        async with self._ble_lock:
            if not self._current(session) or cancel.is_set():
                return
            session.name_requested = True
            try:
                # The name channel is housekeeping. It has no layout parser.
                await self._subscribe(session, name, lambda *_: None, timeout=0.75)
            except (BleakError, TimeoutError):
                pass

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            session = self._session
            if session is None or not self._current(session):
                return
            self.on_disconnect()
            channels = [session.receiver.data]
            if session.name_requested and session.receiver.late_name is not None:
                channels.append(session.receiver.late_name)
            async def unsubscribe() -> None:
                for channel in channels:
                    if (
                        session.client is not self.client
                        or not session.client.is_connected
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
        deadline: float | None = None,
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
                        caller_cancelling()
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
                char = session.receiver.write
                response = "write" in char.properties
                self._record_command_trace(char.uuid, frame, response=response, characteristic=char)
                if on_submit is not None:
                    on_submit()
                async with asyncio.timeout(_GATT_TIMEOUT):
                    await session.client.write_gatt_char(char, frame, response=response)
                if command_frame:
                    note_frame_written(cancel)
                else:
                    note_write_not_counted()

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
            if not await self._write(session, frame, cancel, on_submit=submitted, deadline=deadline):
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

    async def stop_all(self) -> None:
        context = current_command_context()
        if context is None or not any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            await self._release(self._live(), codec.SHORT_RELEASE, 0, None)

    def on_gesture_release(self) -> bool:
        return True

    async def _move_axis(
        self, axis: codec.Axis, up: bool, *, duration_ms: int | None = None,
    ) -> None:
        if axis not in self.profile.layouts[DUROFLEX_STANDARD]:
            raise invalid("duroflex_layout")
        session = self._live()
        loop = asyncio.get_running_loop()
        hold = self.profile.hold
        (release_delay, release) = hold.releases[0]
        frame = motion_command(self.profile, DUROFLEX_STANDARD, axis, up)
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
                on_submit=mark_submitted, deadline=deadline,
            )
            if deadline is not None and self._current(session):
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
                elif cancel.is_set() or (task is not None and task.cancelling()):
                    ended_at = loop.time()
                elif completed_refresh and deadline is not None:
                    ended_at = deadline
                if deadline is not None:
                    ended_at = min(ended_at, deadline)
                release_at = ended_at + release_delay / 1000
                try:
                    if completed_refresh and hold.final_frame and leased is not None and context is not None:
                        await self._final_motion(session, context, frame, release_at)
                finally:
                    await self._release(session, release, release_at, context)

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

    async def move_head_up(self) -> None:
        await self.move_back_up()

    async def move_head_down(self) -> None:
        await self.move_back_down()

    async def _tap(self, command: bytes, tap: Tap) -> None:
        session = self._live()
        cancel = self._coordinator.cancel_command
        submitted_at: float | None = None

        def mark_submitted(at: float) -> None:
            nonlocal submitted_at
            submitted_at = at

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
        return self._standard_verified

    @property
    def supports_motor_control(self) -> bool:
        return self._standard_verified

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self._standard_verified:
            return ()
        return tuple(
            replace(spec, stop_scope="side", scheduler_resource="motor:*",
                    timed_move_fn=partial(self._timed_motor, axis))
            for axis, spec in zip(
                self.profile.layouts[DUROFLEX_STANDARD], super().motor_control_specs, strict=True,
            )
        )

    @staticmethod
    async def _timed_motor(axis: codec.Axis, controller: BedController, up: bool, duration_ms: int) -> None:
        if not isinstance(controller, DuroflexWaveController):
            raise invalid("bed_changed")
        await controller._move_axis(axis, up, duration_ms=duration_ms)

    @property
    def supports_preset_flat(self) -> bool:
        return self._standard_verified

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._standard_verified

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._standard_verified

    @property
    def supports_memory_presets(self) -> bool:
        return self._standard_verified

    @property
    def supports_memory_programming(self) -> bool:
        return self._standard_verified

    @property
    def memory_slot_count(self) -> int:
        return self.profile.memory_slots if self._standard_verified else 0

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
        return frozenset({1, 2})

    def controller_button_available(self, key: str) -> bool:
        return self._standard_verified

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

        return (save(1), save(2)) if self._standard_verified else ()


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant != DUROFLEX_STANDARD:
        raise BedNotConnectedError("duroflex_layout")
    return DuroflexWaveController(ctx.coordinator)
