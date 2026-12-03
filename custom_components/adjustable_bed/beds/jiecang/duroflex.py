"""Duroflex Wave controls on an isolated Jiecang G1 or G3 receiver."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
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
from ...const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    DUROFLEX_NAME_NOTIFY_MS,
    DUROFLEX_STANDARD,
    DUROFLEX_WAVE,
    Layout,
    Tap,
    memory_command,
    motion_command,
)
from ...state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from ..cancellation import cancellable, settled
from ..entity_specs import ControllerButtonSpec
from .controller import JiecangProfileController

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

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
_WAKE_ACTIONS: Final[tuple[codec.Wake, ...]] = ("flat", "zero_g", "anti_snore", "memory_1", "memory_2")
_MASSAGE_ZONES: Final[dict[str, codec.MassageZone]] = {"head": "back", "foot": "legs", "right": "right"}


@dataclass(frozen=True, slots=True)
class Receiver:
    write: BleakGATTCharacteristic
    data: BleakGATTCharacteristic
    late_name: BleakGATTCharacteristic | None


def select_receiver(client: BleakClient, address: str, variant: str | None) -> Receiver:
    """Qualify the selected address's exact, unambiguous service-scoped roles."""
    if variant not in DUROFLEX_WAVE.layouts:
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
    services: BleakGATTServiceCollection
    generation: int
    receiver: Receiver
    layout_seen: asyncio.Event = field(default_factory=asyncio.Event)
    subscribed: bool = False
    name_requested: bool = False
    bootstrap_started: bool = False
    admitted: bool = False
    light: bool | None = None
    massage_reports: dict[str, int] = field(default_factory=dict)
    alarm_visible: bool = False
    alarm: codec.AlarmState | None = None
    clock_requested: bool = False


class DuroflexWaveController(JiecangProfileController):
    """Admit commands only after this connection's data channel reports layout."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, layout: Layout = DUROFLEX_STANDARD, *,
        has_light: bool = False, has_massage: bool = False,
    ) -> None:
        super().__init__(coordinator, DUROFLEX_WAVE, layout)
        self._layout = layout
        self._split = layout in {"standard_3_split_upper", "split_series"}
        self._has_light = has_light
        self._has_massage = has_massage
        self._alarm_seen = False
        self._clock_seen = False
        self._session: _Session | None = None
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
            receiver = select_receiver(client, self._coordinator.address, self._layout)
            session = self._session = _Session(
                client, client.services, self._coordinator.connection_generation, receiver,
            )
            self._write_uuid = receiver.write.uuid

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if sender is receiver.data and self._current(session):
                    payload = bytes(data)
                    self.forward_raw_notification(sender.uuid, payload)
                    self._receive(session, payload)

            await self._subscribe(session, receiver.data, receive, timeout=_GATT_TIMEOUT)
            if not self._current(session):
                raise BedNotConnectedError()
            session.subscribed = True

    def _receive(self, session: _Session, data: bytes) -> None:
        report = codec.parse_notification(data, massage_levels=self.profile.massage_levels)
        if report is None:
            return
        if report.reapply_layout:
            session.layout_seen.set()
        if report.clock_requested:
            self._clock_seen = session.clock_requested = True
            if session.admitted:
                self._coordinator.hass.async_create_task(self._answer_clock(session))
        if report.alarm_visible:
            self._alarm_seen = session.alarm_visible = True
        if report.alarm is not None:
            session.alarm = report.alarm
        if self._has_light and report.legacy_light is not None:
            session.light = report.legacy_light
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(session.light))
        if self._has_massage:
            values = (("head", report.massage_back), ("right" if self._split else "foot", report.massage_legs))
            for zone, value in values:
                if value is not None:
                    session.massage_reports[zone] = session.massage_reports.get(zone, 0) + 1
                    self.forward_controller_state_updates(
                        massage_intensity(zone)(self.profile.massage_levels.index(value))
                    )

    async def _answer_clock(self, session: _Session) -> None:
        async def send(controller: BedController) -> None:
            if controller is self and self._current(session):
                await self.sync_clock()

        await self._coordinator.async_execute_controller_command(
            send, cancel_running=False, read_positions_after_operation=False,
            admit_if=lambda: self._current(session),
        )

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
                if session.clock_requested and not await self._write(
                    session, codec.clock(dt_util.now()), cancel, command_frame=False,
                ):
                    raise BedNotConnectedError("duroflex_layout_report")
        except TimeoutError as error:
            raise BedNotConnectedError("duroflex_layout_report") from error
        if cancel.is_set() or not self._current(session) or not session.layout_seen.is_set():
            raise BedNotConnectedError("duroflex_layout_report")
        session.admitted = True
        # HA can retain this controller for capability checks after disconnect.
        # Every command still needs a live, separately admitted session.
        self._layout_verified = True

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
        if axis not in self.profile.layouts[self._layout]:
            raise invalid("duroflex_layout")
        session = self._live()
        loop = asyncio.get_running_loop()
        hold = self.profile.hold
        (release_delay, release) = hold.releases[0]
        frame = motion_command(self.profile, self._layout, axis, up)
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
        await self._move_axis("head" if "head" in self.profile.layouts[self._layout] else "back", True)

    async def move_head_down(self) -> None:
        await self._move_axis("head" if "head" in self.profile.layouts[self._layout] else "back", False)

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
        return self._layout_verified

    @property
    def supports_motor_control(self) -> bool:
        return self._layout_verified

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self._layout_verified:
            return ()
        labels = {"head": "neck"}
        if self._split:
            labels["back"] = "back_left"
        return tuple(
            replace(spec, stop_scope="side", scheduler_resource="motor:*",
                    timed_move_fn=partial(self._timed_motor, axis),
                    translation_key=labels.get(axis, spec.translation_key))
            for axis, spec in zip(
                self.profile.layouts[self._layout], super().motor_control_specs, strict=True,
            )
        )

    @staticmethod
    async def _timed_motor(axis: codec.Axis, controller: BedController, up: bool, duration_ms: int) -> None:
        if not isinstance(controller, DuroflexWaveController):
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

        return (save(1), save(2)) if self._layout_verified else ()

    @property
    def supports_lights(self) -> bool:
        return self._layout_verified and self._has_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        session = self._live()
        target = None if session.light is None else not session.light
        # On/off needs a fresh report before another relative write.
        session.light = None
        with self.sent_state(
            UNDER_BED_LIGHTS_ON(target),
            is_current=lambda: self._current(session) and session.light is None,
        ):
            await self._tap(codec.light_toggle(), self.profile.recall)

    async def _set_light(self, enabled: bool) -> None:
        light = self._live().light
        if light is None:
            raise self.not_supported("light on/off without receiver state")
        if light != enabled:
            await self.lights_toggle()

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    @property
    def supports_massage(self) -> bool:
        return self._layout_verified and self._has_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    supports_massage_off_control = supports_massage_mode_step_control = supports_massage_intensity_control

    @property
    def massage_intensity_max(self) -> int:
        return len(self.profile.massage_levels) - 1

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["head", "right" if self._split else "foot"]

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if not self.supports_massage or zone not in self.massage_intensity_zones:
            raise self.not_supported("massage zone")
        if not 0 <= level <= self.massage_intensity_max:
            raise self.not_supported("massage level")
        frame = codec.massage(_MASSAGE_ZONES[zone], self.profile.massage_levels[level])
        await self._write_massage_levels(frame, {zone: level})

    async def _write_massage_levels(self, frame: bytes, levels: dict[str, int]) -> None:
        session = self._live()
        with ExitStack() as updates:
            for zone, level in levels.items():
                reports = session.massage_reports.get(zone, 0)
                updates.enter_context(self.sent_state(
                    massage_intensity(zone)(level),
                    is_current=lambda zone=zone, reports=reports: (
                        self._current(session) and session.massage_reports.get(zone, 0) == reports
                    ),
                ))
            await self.write_command(frame)

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self.write_command(codec.massage_mode())

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self._write_massage_levels(
            codec.massage_stop(), dict.fromkeys(self.massage_intensity_zones, 0),
        )

    @property
    def supports_clock_sync(self) -> bool:
        return self._clock_seen

    async def sync_clock(self) -> None:
        if not self._live().clock_requested:
            raise self.not_supported("clock")
        await self.write_command(codec.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._alarm_seen:
            return None
        return AlarmCapability(
            wake_actions=_WAKE_ACTIONS, weekdays=True,
            massage_levels=3 if self.supports_massage else 0,
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if not self._live().alarm_visible:
            raise self.not_supported("wake alarm")
        wake = next((action for action in _WAKE_ACTIONS if action == alarm.wake_action), None)
        if wake is None:
            raise self.not_supported("wake action")
        await self.write_command(codec.alarm(
            alarm.enabled, tuple(day in alarm.weekdays for day in range(7)), alarm.hour, alarm.minute,
            wake, alarm.head_massage_level, alarm.foot_massage_level,
        ))

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        alarm = self._session.alarm if self._session is not None else None
        return {"alarm": asdict(alarm)} if alarm is not None else {}


async def build_controller(ctx: BuildContext) -> BedController:
    layout = next((layout for layout in DUROFLEX_WAVE.layouts if layout == ctx.variant), None)
    if layout is None:
        raise BedNotConnectedError("duroflex_layout")
    return DuroflexWaveController(
        ctx.coordinator, layout,
        has_light=ctx.data.get(CONF_HAS_LIGHT) is True,
        has_massage=ctx.data.get(CONF_HAS_MASSAGE) is True,
    )
