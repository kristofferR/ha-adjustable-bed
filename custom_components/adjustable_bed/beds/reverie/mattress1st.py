"""Mattress1st controls on one explicitly qualified receiver and live link."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ...bluetooth_freshness import has_fresh_complete_local_name_from_source
from ...bluetooth_transport import client_source, client_uses_esphome_proxy
from ...card import memory_card, motor_card
from ...codec.personal_comfort import xor
from ...command_scheduler import (
    CommandKind,
    capture_caller_cancellation,
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import LATCHED_HOLD_CEILING_MS, NO_EXECUTION_CAPABILITIES, ExecutionCapabilities
from ...profiles import mattress1st as app
from ...state_keys import LIGHT_LEVEL, LIGHT_TIMER_OPTION, massage_intensity
from ..base import BedController, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, massage_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    MotorControlSpec,
    PositionNumberSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ...command_scheduler import CommandContext
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

RECEIVER_ERROR: Final = "mattress1st_receiver"
_WRITE_TIMEOUT: Final = 1.0
# Keep the ESPHome API's 30-second response waiter intact, with an outer bound.
_PROXY_RESPONSE_TIMEOUT: Final = 31.0
_STOP_UNCONFIRMED: Final = "mattress1st_stop_unconfirmed"
_RESPONSE_FENCED: Final = StateKey[bool]("mattress1st_response_fenced")
_DIRECTION_ROUTE: Final = StateKey[bool]("mattress1st_direction_route")
_PENDING_LIFT: Final = StateKey[int | None]("mattress1st_pending_lift_generation")
_COVER_STOP: Final = StateKey[bool | None]("mattress1st_cover_stop")
_LIGHT_TIMER_GENERATION: Final = StateKey[int | None]("mattress1st_light_timer_generation")
_LIFT_TARGET: Final = {
    zone: StateKey[int | None](f"mattress1st_{zone}_lift_target") for zone in app.LIFT_TARGETS
}
_BOUNDED_BUTTONS: Final = frozenset({"preset_zero_g", *app.MASSAGE_STEPS})
_COMPOUND_BUTTONS: Final = frozenset({"massage_full", "massage_wave_1", "massage_wave_2"})


def require_confirmation(data: Mapping[str, object], address: str) -> None:
    """Require the address the owner verified in Mattress1st Remote."""
    if not app.confirmed_address(data, address):
        raise BedNotConnectedError(RECEIVER_ERROR)


def require_name(hass: HomeAssistant, address: str, source: str | None) -> None:
    """Require the exact complete name on a fresh connectable record from this route."""
    if not has_fresh_complete_local_name_from_source(hass, address, source, app.RECEIVER_NAME):
        raise BedNotConnectedError("mattress1st_advertisement")


def require_selected_route(client: BleakClient, expected_source: str | None) -> None:
    """HA can choose a different scanner even when given a preferred BLEDevice."""
    actual_source = client_source(client)
    if not expected_source or actual_source != expected_source:
        raise BedNotConnectedError(
            "mattress1st_route_changed",
            expected=expected_source or "unknown",
            actual=actual_source or "unknown",
            backend=type(client._backend).__name__,
        )


def select_control(client: BleakClient, address: str) -> BleakGATTCharacteristic:
    """Bind one compatible writer from the actual client's service table."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError(RECEIVER_ERROR)
    # HaMgmt and other opaque backends may queue or retry past admission.
    # BlueZ has an explicit retry guard. ESPHome submits before its first wait.
    if native_bluez_backend(client) is None and not client_uses_esphome_proxy(client):
        raise BedNotConnectedError("mattress1st_backend")
    table = client.services
    services = [service for service in table if service.uuid.lower() == app.SERVICE_UUID]
    if len(services) != 1:
        raise BedNotConnectedError(RECEIVER_ERROR)
    writers = [
        char
        for service in table
        for char in service.characteristics
        if char.uuid.lower() == app.CONTROL_UUID
    ]
    if (
        len(writers) != 1
        or writers[0] not in services[0].characteristics
        or not {"write", "write-without-response"}.intersection(writers[0].properties)
        or table.get_characteristic(writers[0].handle) is not writers[0]
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    return writers[0]


def supports_bounded_release(client: BleakClient, control: BleakGATTCharacteristic) -> bool:
    """ESPHome submits a write command without registering an ATT response waiter."""
    return client_uses_esphome_proxy(client) and "write-without-response" in control.properties


@dataclass(slots=True)
class _Link:
    session: ControllerSession
    client: BleakClient
    control: BleakGATTCharacteristic
    backend: object
    response: bool
    bounded_release: bool
    generation: int
    response_pending: bool = False
    response_fenced: bool = False


class _WriteEnded(Exception):
    """The command ended before its next frame could be submitted."""


def require_stop_on_origin(
    context: CommandContext | None,
    admitted: Callable[[], Awaitable[None]] | None,
) -> Callable[[], Awaitable[None]]:
    """Select STOP ownership before waiting for the command writer."""
    if context is not None:
        # The originating motion can outlive its controller and a reconnect.
        for owner in context.preempted_contexts:
            if (capture := owner.capture_original_stop) is not None:
                admitted = capture()
                break
    if admitted is None:
        raise BedNotConnectedError(_STOP_UNCONFIRMED)
    return admitted


class Mattress1stController(BedController):
    """Write-only Mattress1st actions with original-link release."""

    _link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return app.CONTROL_UUID

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({app.CONTROL_UUID})

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION if self.held_control_options else NO_EXECUTION_CAPABILITIES

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError()
        require_confirmation(self._coordinator.entry.data, session.address)
        require_name(session.hass, session.address, client_source(client))
        control = select_control(client, session.address)
        self._link = _Link(
            session, client, control, client._backend,
            "write" in control.properties, supports_bounded_release(client, control),
            self._coordinator.connection_generation,
        )
        self.forward_controller_state_updates(
            _DIRECTION_ROUTE(self._link.bounded_release),
            LIGHT_TIMER_OPTION(None),
            _LIGHT_TIMER_GENERATION(None),
        )

    async def async_validate_linked_readiness(self) -> None:
        self._live()

    def on_disconnect(self) -> None:
        self._link = None

    def _live(self, original: _Link | None = None) -> _Link:
        link = self._link
        if (
            link is None
            or (original is not None and link is not original)
            or self._coordinator.controller is not self
            or not link.session.is_current()
            or link.client._backend is not link.backend
            or link.client.services.get_characteristic(link.control.handle) is not link.control
        ):
            raise BedNotConnectedError()
        return link

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        release: bool = False,
        bounded: bool = False,
    ) -> None:
        self._live(link)
        if bounded and not link.bounded_release:
            note_frame_skipped()
            raise BedNotConnectedError("mattress1st_bounded_release_required")
        response = link.response and not bounded
        context = current_command_context()
        safety = release or (context is not None and context.kind is CommandKind.STOP)
        caller_is_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()

        def admit() -> None:
            self._live(link)
            now = loop.time()
            if not safety and (
                cancel.is_set()
                or caller_is_cancelling()
                or (deadline is not None and now >= deadline)
                or (
                    context is not None
                    and (
                        (context.hold_deadline is not None and now >= context.hold_deadline)
                        or (
                            context.caller_is_cancelling is not None
                            and context.caller_is_cancelling()
                        )
                    )
                )
            ):
                note_frame_skipped()
                raise _WriteEnded

        def submit() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        backend = native_bluez_backend(link.client)

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.control, outbound, response=response,
                admit=admit, on_submit=on_submit,
            )

        async def proxy_response_write(outbound: bytes) -> None:
            from aioesphomeapi.core import BluetoothGATTAPIError

            # ESPHome responses identify only the address and handle. Never give
            # a late response a new waiter on this link after an uncertain write.
            error_key = "mattress1st_response_unconfirmed"
            if link.response_fenced:
                note_frame_skipped()
                raise BedNotConnectedError(error_key)
            submit()
            link.response_pending = True
            try:
                async with asyncio.timeout(_PROXY_RESPONSE_TIMEOUT):
                    await link.client.write_gatt_char(link.control, outbound, response=True)
                    note_write_not_counted()  # The shared write lane counts this operation.
            except (Exception, asyncio.CancelledError) as err:
                if isinstance(err, BleakError) and isinstance(err.__cause__, BluetoothGATTAPIError):
                    raise  # The proxy returned a definitive GATT error for this write.
                link.response_fenced = True
                if self._link is link and link.session.is_current():
                    self.forward_controller_state_updates(_RESPONSE_FENCED(True))
                if isinstance(err, asyncio.CancelledError):
                    raise
                raise BedNotConnectedError(error_key) from err
            finally:
                link.response_pending = False

        proxy_response = backend is None and response
        await self._write_gatt_with_retry(
            link.control.uuid,
            frame,
            cancel_event=cancel,
            expected_client=link.client,
            characteristic=link.control,
            response=response,
            on_submit=submit if backend is None and not proxy_response else None,
            write_operation=(
                bluez_write if backend is not None else proxy_response_write if proxy_response else None
            ),
            settle_write=True,
            write_timeout=None if proxy_response else _WRITE_TIMEOUT,
            track_command_write=not release,
        )
        self._live(link)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.TAP_MS,
        cancel_event: asyncio.Event | None = None,
        *,
        lift_preset: bool = False,
    ) -> None:
        if repeat_count != 1:
            raise self.not_supported("repeated Mattress1st commands")
        link = self._live()
        context = current_command_context()

        def bind_stop() -> None:
            self._bind_original_stop(context, lambda: self._capture_link_stop(link))
            self._update_cover_stop(self._coordinator.controller_state.get(_PENDING_LIFT))

        try:
            await self._write(
                link, command, cancel_event or self._coordinator.cancel_command,
                on_submit=bind_stop if lift_preset else None,
            )
        except _WriteEnded:
            return

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        async def lift(zone: str, controller: BedController, value: float) -> None:
            await require_controller(controller, Mattress1stController).set_lift_target(zone, value)

        return tuple(
            ControllerNumberSpec(
                key, key, key, 0, app.LIFT_TARGET_MAX, 1, partial(lift, zone),
                assumed_state=True, card=motor_card("back" if zone == "head" else "legs"),
            )
            for zone, key in _LIFT_TARGET.items()
        )

    async def set_lift_target(self, zone: str, value: float) -> None:
        if zone not in app.LIFT_TARGETS or isinstance(value, bool) or (
            value not in range(app.LIFT_TARGET_MAX + 1)
        ):
            raise invalid("mattress1st_lift_target_invalid")
        link = self._live()
        target = int(value)
        with self.sent_state(_LIFT_TARGET[zone](target), is_current=link.session.is_current):
            await self.write_command(app.value_frame(app.LIFT_TARGETS[zone], target), lift_preset=True)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                requires_live_connection=True,
                reconnect_direction_state=_DIRECTION_ROUTE,
                stop_only_state=_COVER_STOP,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side",
                    press_hold_ms=None, timed_move=False,
                ),
            )
            for spec in super().motor_control_specs
            if spec.key in {"back", "legs"}
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        try:
            link = self._live()
        except BedNotConnectedError:
            return ()
        return tuple(app.DIRECTIONS) if link.bounded_release else ()

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        raise self.not_supported("timed movement")

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.DIRECTIONS or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise self.not_supported("this held movement")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._press(app.DIRECTIONS[control], app.LIFT_RELEASE, self.leased_hold_ms(duration_ms))

    async def _press(self, opcode: int, release_opcode: int, duration_ms: int = app.TAP_MS) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        if not link.bounded_release:
            note_frame_skipped()
            raise BedNotConnectedError("mattress1st_bounded_release_required")
        context = current_command_context()
        lift = release_opcode == app.LIFT_RELEASE
        loop = asyncio.get_running_loop()
        deadline = loop.time() + min(duration_ms, LATCHED_HOLD_CEILING_MS) / 1000
        submitted = False
        released = False

        def has_receipt() -> bool:
            return released

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if lift:
                self._bind_original_stop(context, lambda: self._capture_link_stop(link, has_receipt))
                self._update_cover_stop(link.generation)

        async def release() -> None:
            nonlocal released
            if not submitted:
                return
            await self._write(link, xor(release_opcode), asyncio.Event(), release=True, bounded=True)
            if lift:
                released = True
                if context is not None:
                    context.cleanup_stop_sent = True
                self._update_cover_stop(None)

        interrupted: asyncio.CancelledError | None = None
        async with self.releasing(release):
            timeout = asyncio.timeout_at(deadline)
            try:
                async with timeout:
                    await cancellable(
                        self._write(
                            link, xor(opcode), cancel, deadline=deadline,
                            on_submit=mark_submitted, bounded=True,
                        ),
                        cancel,
                    )
                    if submitted:
                        await cancel.wait()
            except _WriteEnded:
                pass
            except TimeoutError:
                if not timeout.expired():
                    raise
                if not submitted:
                    note_frame_skipped()
            except asyncio.CancelledError as err:
                if not submitted:
                    note_frame_skipped()
                task = asyncio.current_task()
                if not cancel.is_set() or (task is not None and task.cancelling()):
                    # Let this command report any failed release before cancellation escapes.
                    interrupted = err
        if interrupted is not None:
            raise interrupted

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.TAP_MS)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    def _bind_original_stop(
        self,
        context: CommandContext | None,
        capture: Callable[[], Callable[[], Awaitable[None]] | None],
    ) -> None:
        if context is None:
            return
        if context.capture_original_stop is None:
            active = self._coordinator.command_scheduler.active
            if active is not None and active.context is context:
                active.future.add_done_callback(self._on_stop_owner_settled)
        context.capture_original_stop = capture

    def _on_stop_owner_settled(self, _future: asyncio.Future[None]) -> None:
        self._update_cover_stop(self._coordinator.controller_state.get(_PENDING_LIFT))

    def _update_cover_stop(self, pending: int | None) -> None:
        active = self._coordinator.command_scheduler.active
        has_owner = (
            active is not None
            and active.context.active
            and active.context.capture_original_stop is not None
        )
        self.forward_controller_state_updates(
            _PENDING_LIFT(pending), _COVER_STOP(True if pending is not None or has_owner else None)
        )

    def capture_stop(self) -> Callable[[], Coroutine[object, object, None]] | None:
        """Bind STOP to a link that is free of response waits."""
        link = self._link
        pending = self._coordinator.controller_state.get(_PENDING_LIFT)
        if link is None or (pending is not None and pending != link.generation):
            return None
        return self._capture_link_stop(link)

    def _capture_link_stop(
        self,
        link: _Link,
        has_receipt: Callable[[], bool] | None = None,
    ) -> Callable[[], Coroutine[object, object, None]] | None:
        if link.response_pending and link.bounded_release:
            return None

        async def stop() -> None:
            if has_receipt is not None and has_receipt():
                return
            try:
                with command_frames_counted():
                    # A link without the bounded lane takes STOP the way it takes a preset.
                    await self._write(
                        link, xor(app.LIFT_RELEASE), asyncio.Event(), bounded=link.bounded_release
                    )
            except (ConnectionError, BleakError, TimeoutError) as err:
                raise BedNotConnectedError(_STOP_UNCONFIRMED) from err
            if self._coordinator.controller_state.get(_PENDING_LIFT) == link.generation:
                self._update_cover_stop(None)

        return stop

    async def stop_all(self) -> None:
        stop = require_stop_on_origin(current_command_context(), self.capture_stop())
        await stop()

    move_head_stop = stop_all
    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    async def preset_flat(self) -> None:
        await self.write_command(xor(app.PRESETS["flat"]), lift_preset=True)

    async def preset_zero_g(self) -> None:
        await self._press(app.PRESETS["zero_g"], app.LIFT_RELEASE)

    async def preset_anti_snore(self) -> None:
        await self.write_command(xor(app.PRESETS["anti_snore"]), lift_preset=True)

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return app.MEMORY_SLOTS

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def preset_memory(self, memory_num: int) -> None:
        await self.write_command(app.memory(memory_num), lift_preset=True)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self.write_command(app.memory(memory_num, save=True))

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return _BOUNDED_BUTTONS | frozenset(
            f"program_memory_{slot}" for slot in range(1, self.memory_slot_count + 1)
        )

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        await self.write_command(app.NIGHTLIGHT_TOGGLE)

    @property
    def supports_light_level_control(self) -> bool:
        return True

    @property
    def light_level_max(self) -> int:
        return app.LIGHT_LEVEL_MAX

    async def set_light_level(self, level: int) -> None:
        if type(level) is not int or not 0 <= level <= app.LIGHT_LEVEL_MAX:
            raise invalid("value_out_of_range", min=0, max=app.LIGHT_LEVEL_MAX, step=1)
        link = self._live()
        frame = app.nightlight_brightness(level)
        state = self._coordinator.controller_state
        timeout = state.get(LIGHT_TIMER_OPTION)
        if timeout is None or state.get(_LIGHT_TIMER_GENERATION) != link.generation:
            # Preserve the receiver's timer until the caller supplies a value.
            with self.sent_state(LIGHT_LEVEL(level), is_current=link.session.is_current):
                await self.write_command(frame)
            return
        timer_frame = app.nightlight_timeout(app.LIGHT_TIMER_OPTIONS.index(timeout) * 60)
        with self.sent_state(
            LIGHT_LEVEL(level), LIGHT_TIMER_OPTION(timeout), _LIGHT_TIMER_GENERATION(link.generation),
            is_current=link.session.is_current,
        ):
            await self._sequence((frame, timer_frame), require_response=False)

    @property
    def supports_light_timer(self) -> bool:
        return True

    @property
    def light_timer_options(self) -> list[str]:
        return list(app.LIGHT_TIMER_OPTIONS)

    async def set_light_timer(self, timer_option: str) -> None:
        try:
            minutes = app.LIGHT_TIMER_OPTIONS.index(timer_option)
        except ValueError as err:
            raise invalid("option_unavailable") from err
        link = self._live()
        with self.sent_state(
            LIGHT_TIMER_OPTION(timer_option), _LIGHT_TIMER_GENERATION(link.generation),
            is_current=link.session.is_current,
        ):
            await self.write_command(app.nightlight_timeout(minutes * 60))

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def supports_massage_intensity_control(self) -> bool:
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(app.MASSAGE_LEVELS)

    def massage_intensity_min(self, zone: str) -> int:
        return app.MASSAGE_LEVEL_MIN

    @property
    def massage_intensity_max(self) -> int:
        return app.MASSAGE_LEVEL_MAX

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in app.MASSAGE_LEVELS:
            raise invalid("option_unavailable")
        if type(level) is not int or not app.MASSAGE_LEVEL_MIN <= level <= app.MASSAGE_LEVEL_MAX:
            raise invalid("value_out_of_range", min=app.MASSAGE_LEVEL_MIN, max=app.MASSAGE_LEVEL_MAX, step=1)
        link = self._live()
        with self.sent_state(massage_intensity(zone)(level), is_current=link.session.is_current):
            await self.write_command(app.value_frame(app.MASSAGE_LEVELS[zone], level))

    async def massage_off(self) -> None:
        with self.sent_state(*(massage_intensity(zone)(None) for zone in app.MASSAGE_LEVELS)):
            await self.write_command(xor(app.MASSAGE_STOP))

    async def _step_massage(self, zone: str, direction: str) -> None:
        with self.sent_state(massage_intensity(zone)(None)):
            await self._press(app.MASSAGE_STEPS[f"massage_{zone}_{direction}"], app.MASSAGE_RELEASE)

    async def massage_head_up(self) -> None:
        await self._step_massage("head", "up")

    async def massage_head_down(self) -> None:
        await self._step_massage("head", "down")

    async def massage_foot_up(self) -> None:
        await self._step_massage("foot", "up")

    async def massage_foot_down(self) -> None:
        await self._step_massage("foot", "down")

    async def _sequence(self, frames: tuple[bytes, bytes], *, require_response: bool = True) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        if require_response and not link.response:
            raise self.not_supported("ordered massage on this Bluetooth channel")
        try:
            for frame in frames:
                await self._write(link, frame, cancel)
        except _WriteEnded:
            return

    def controller_button_available(self, key: str) -> bool:
        if key not in (_COMPOUND_BUTTONS | _BOUNDED_BUTTONS):
            return super().controller_button_available(key)
        try:
            link = self._live()
        except BedNotConnectedError:
            return False
        if key in _BOUNDED_BUTTONS:
            return link.bounded_release
        return link.response and not link.response_fenced

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                key=f"program_memory_{slot}",
                name=f"Save memory {slot}",
                translation_key=f"program_memory_{slot}",
                icon="mdi:content-save",
                press_fn=lambda controller: controller.program_memory(slot),
                confirmed_press_fn=lambda controller: controller.program_memory_confirmed(slot),
                requires_confirmation=True,
                enforce_confirmation=True,
                cancel_movement=False,
                card=memory_card(slot, save=True),
            )

        def sequence(key: str, label: str, frames: tuple[bytes, bytes]) -> ControllerButtonSpec:
            async def press(controller: BedController) -> None:
                bed = require_controller(controller, Mattress1stController)
                level = app.MASSAGE_LEVEL_MAX if key == "massage_full" else None
                with bed.sent_state(*(massage_intensity(zone)(level) for zone in app.MASSAGE_LEVELS)):
                    await bed._sequence(frames)

            return massage_button(key, label, press, requires_live_connection=True)

        zero_g = catalog_button(
            "preset_zero_g", "Zero gravity", lambda controller: controller.preset_zero_g(),
            kind=Kind.PRESET, requires_live_connection=True, invalidates_position=True,
        )
        assert zero_g is not None
        return (
            *(save(slot) for slot in range(1, self.memory_slot_count + 1)),
            zero_g,
            *(massage_button(key, label, press, requires_live_connection=True) for key, label, press in (
                ("massage_head_up", "Head massage up", lambda controller: controller.massage_head_up()),
                ("massage_head_down", "Head massage down", lambda controller: controller.massage_head_down()),
                ("massage_foot_up", "Foot massage up", lambda controller: controller.massage_foot_up()),
                ("massage_foot_down", "Foot massage down", lambda controller: controller.massage_foot_down()),
            )),
            sequence("massage_full", "Full massage", app.full_massage()),
            *(
                sequence(f"massage_wave_{i}", f"Massage wave {i}", app.wave(op))
                for i, op in enumerate(app.WAVES, start=1)
            ),
        )


async def build_controller(ctx: BuildContext) -> Mattress1stController:
    """Reject a profile copied to another receiver."""
    require_confirmation(ctx.data, ctx.coordinator.address)
    return Mattress1stController(ctx.coordinator)
