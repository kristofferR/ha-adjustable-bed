"""Softide 3.3.5 controls and original-link key release."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...address_lock import async_get_connect_lock
from ...bluetooth_transport import client_source, esphome_backend
from ...card import CARD_MASSAGE, CARD_MASSAGE_TIMER
from ...codec import sleep_assistant as wire
from ...command_scheduler import (
    capture_caller_cancellation,
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
)
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import softide_335 as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, massage_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerTemperatureSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..proxy_write import proxy_link, write_proxy_response
from ..running_position import RunningPosition
from . import softide_335_heat as heat
from . import softide_335_link as transport

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ...execution import ExecutionCapabilities
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


_LOGGER = logging.getLogger(__name__)
_MASSAGE_MODE = StateKey[str | None]("softide_335_massage_mode")


class _PressEnded(Exception):
    """This key can no longer be sent within its admitted press."""


class Softide335Controller(RunningPosition):
    """Run a single key at a time on the explicitly selected receiver."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        variant: str,
        receiver_name: str | None,
        model: str = app.DEFAULT_MODEL,
        yoga_unlisted: bool = False,
    ) -> None:
        super().__init__(coordinator)
        self._variant = variant
        self._receiver_name = receiver_name
        self._model = model
        self._yoga = model in app.YOGA_MODELS or model == app.UNLISTED_MODEL and yoga_unlisted
        self._layout = app.layout_for_model(model)
        self._moves = app.movement_for_layout(self._layout)
        self._link: transport.Link | None = None
        self._frequency_restore_pending = False
        self._music_massage_active = False
        self._notify_token: object | None = None
        self._heat_targets: dict[wire.SoftideHeatZone, int] = {}
        self._heat_durations: dict[wire.SoftideHeatZone, int] = {}
        self._heat_commanded_power: dict[wire.SoftideHeatZone, bool] = {}
        self._heat_reported: dict[wire.SoftideHeatZone, wire.SoftideHeatStatus] = {}

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def control_characteristic_uuid(self) -> str:
        return app.ROUTES[self._variant].write

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._moves)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        standard = {spec.key: spec for spec in super().motor_control_specs}

        def spec(motor: str) -> MotorControlSpec:
            hold = ControllerMotorHoldSpec(
                f"{motor}_up", f"{motor}_down", stop_scope="side", press_hold_ms=None
            )
            if motor in ("back", "legs"):
                return replace(standard[motor], hold=hold)
            return MotorControlSpec(
                motor,
                app.MOTOR_TRANSLATION_KEYS.get(motor, motor),
                partial(_tap, f"{motor}_up"),
                partial(_tap, f"{motor}_down"),
                lambda controller: controller.stop_all(),
                hold=hold,
            )

        motors = dict.fromkeys(control.rpartition("_")[0] for control in self._moves)
        return tuple(map(spec, motors))

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError(transport.RECEIVER_ERROR)
        link = transport.qualify(
            session.hass, client, session.address, self._variant, self._receiver_name
        )
        if not session.is_current():
            raise BedNotConnectedError(transport.RECEIVER_ERROR)
        physical_is_current = link.is_current
        link.is_current = lambda: session.is_current() and physical_is_current()
        self._link = link
        if self.requires_notification_channel:
            try:
                await session.async_start_notify()
            except BleakError, OSError, TimeoutError:
                self._require_current(link)
                _LOGGER.debug("Softide notification subscription failed", exc_info=True)

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._connected_link()
        if (
            self._model in app.HEATING_MODELS
            and self._variant == "sfd1_p1"
            and self._notify_token is not None
            and self._frame_response(link, len(app.HEAT_QUERIES[0])) is not None
        ):
            try:
                await self._query_heat(link, asyncio.Event())
            except BleakError, OSError, TimeoutError:
                self._require_current(link)
                _LOGGER.debug("Softide heating query failed", exc_info=True)

    async def async_resume_session(self) -> None:
        self._connected_link()

    def on_disconnect(self) -> None:
        self._link = None
        self._notify_token = None
        self._heat_reported.clear()
        if self.requires_notification_channel:
            self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, None)
        if self._massage_group in (4, 5):
            self.forward_controller_state_update(_MASSAGE_MODE, None)
        if self._model in app.HEATING_MODELS:
            for state in heat.ZONES.values():
                self.forward_controller_state_updates(state.actual(None), state.remaining(None))
                if self._variant == "sfd1_p1":
                    self.forward_controller_state_update(state.power, None)

    @property
    def requires_notification_channel(self) -> bool:
        return self._layout in app.MASSAGE_TIMER_LAYOUTS or (
            self._model in app.HEATING_MODELS and self._variant == "sfd1_p1"
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._connected_link()
        async with self.ble_lock:
            self._require_current(link)
            if self._notify_token is not None:
                return
            token = self._notify_token = object()

            def receive(_sender: object, data: bytearray) -> None:
                if (
                    self._notify_token is token
                    and self._link is link
                    and link.is_current()
                    and not link.fenced
                    and self._coordinator.controller is self
                ):
                    self._receive(bytes(data), link.notifier.uuid)

            try:
                await link.client.start_notify(link.notifier, receive)
                self._require_current(link)
            except BaseException:
                if self._notify_token is token:
                    self._notify_token = None
                raise

    async def stop_notify(self) -> None:
        link = self._link
        token = self._notify_token
        if link is None or token is None:
            return
        async with self.ble_lock:
            if self._link is link and self._notify_token is token:
                self._notify_token = None
                if link.client.is_connected:
                    await link.client.stop_notify(link.notifier)

    def _receive(self, data: bytes, uuid: str) -> None:
        self.forward_raw_notification(uuid, data, log_payload=False)
        if self._layout in app.MASSAGE_TIMER_LAYOUTS:
            minutes = wire.softide_335_massage_minutes(
                data,
                json_route=self._variant == "sfd1_p2",
            )
            if minutes is not None:
                self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, minutes)
        if self._model in app.HEATING_MODELS and self._variant == "sfd1_p1":
            if (status := wire.softide_heat_status(data)) is not None:
                self._heat_reported[status.zone] = status
                keys = heat.ZONES[status.zone]
                self.forward_controller_state_updates(
                    keys.power(status.enabled),
                    keys.actual(status.temperature),
                    keys.remaining(status.remaining_minutes),
                )

    def _require_current(self, link: transport.Link, *, release: bool = False) -> None:
        # An unanswered write bars new keys, never a release or Stop.
        if link.fenced and not release:
            raise BedNotConnectedError(transport.UNCONFIRMED)
        if (
            self._link is not link
            or not link.is_current()
            or self._coordinator.controller is not self
        ):
            raise BedNotConnectedError

    def _connected_link(self) -> transport.Link:
        if (link := self._link) is None:
            raise BedNotConnectedError
        self._require_current(link)
        return link

    @staticmethod
    def _frame_response(link: transport.Link, size: int) -> bool | None:
        if link.response:
            return True
        if size <= link.writer.max_write_without_response_size:
            return False
        return True if "write" in link.writer.properties else None

    async def _proxy_response(
        self,
        link: transport.Link,
        frame: bytes,
        submit: Callable[[], None],
        *,
        release: bool = False,
        release_follows: bool = False,
    ) -> None:
        """Keep the address fenced until this write replies or its original proxy closes."""
        from aioesphomeapi.core import BluetoothGATTAPIError

        proxy, peer = esphome_backend(link.client), link.proxy
        assert peer is not None
        address_lock = async_get_connect_lock(self._coordinator.hass, self._coordinator.address)
        if proxy is None or not peer.matches(proxy):
            raise BedNotConnectedError(transport.RECEIVER_ERROR)
        if release and link.fenced:
            await write_proxy_response(
                link.client, proxy, address_lock, link.writer, frame,
                asyncio.get_running_loop().time() + transport.IO_TIMEOUT,
                admit=submit, on_submit=None, owner=None, release=True,
            )
            return

        async def confirm_disconnect() -> None:
            def original_route() -> bool:
                backend = getattr(link.client, "_backend", None)
                return (
                    (backend is None or backend is proxy)
                    and client_source(link.client) in (None, peer.source)
                    and peer.matches(proxy)
                )

            if not original_route():
                raise BedNotConnectedError(transport.UNCONFIRMED)
            try:
                # The backend waits for the proxy's connected=False response.
                await proxy.disconnect()
                if not original_route() or proxy.is_connected:
                    raise BedNotConnectedError(transport.UNCONFIRMED)
            finally:
                if original_route() and (untrack := getattr(link.client, "_untrack_if_down", None)):
                    untrack()

        if not address_lock.reserve_proxy_write(
            confirm_disconnect, link=proxy_link(link.client, proxy, link.writer),
        ):
            note_frame_skipped()
            raise BedNotConnectedError(transport.UNCONFIRMED)
        replied = True
        try:
            try:
                submit()
                replied = False
                async with asyncio.timeout(transport.IO_TIMEOUT):
                    await link.client.write_gatt_char(link.writer, frame, response=True)
                self._require_current(link)
                replied = True
                note_write_not_counted()  # The shared writer tracks this command frame.
            except BleakError as err:
                cause = err.__cause__
                replied = replied or (
                    isinstance(cause, BluetoothGATTAPIError)
                    and cause.error.error > 0
                    and cause.error.address == peer.address
                    and cause.error.handle == link.writer.handle
                    and link.is_current()
                )
                raise
            finally:
                if not replied:
                    link.fenced = True
                address_lock.finish_proxy_write(confirm_disconnect, settled=replied)
        except (Exception, asyncio.CancelledError) as err:
            if replied:
                raise
            if not release_follows:
                await self._close_unanswered()
            raise BedNotConnectedError(transport.UNCONFIRMED) from err

    async def _close_unanswered(self) -> None:
        """Close the proxy link that still owes an answer."""
        address_lock = async_get_connect_lock(self._coordinator.hass, self._coordinator.address)
        try:
            async with asyncio.timeout(transport.IO_TIMEOUT):
                await address_lock.async_confirm_proxy_disconnect()
        except BleakError, OSError, TimeoutError:
            _LOGGER.debug("Could not confirm closure of the Softide proxy link", exc_info=True)

    async def _write(
        self,
        link: transport.Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        check_press: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        cleanup: bool = False,
        release_follows: bool = False,
    ) -> None:
        response = self._frame_response(link, len(frame))
        if response is None:
            note_frame_skipped()
            raise invalid("softide_335_frame_size")

        def admit() -> None:
            self._require_current(link, release=cleanup)
            if check_press is not None:
                check_press()

        def submit() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        backend = native_bluez_backend(link.client)

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client,
                backend,
                link.writer,
                outbound,
                response=response,
                admit=admit,
                on_submit=on_submit,
                retry_in_progress=False,
                track_command_write=not cleanup,
            )

        async def proxy_write(outbound: bytes) -> None:
            await self._proxy_response(
                link, outbound, submit, release=cleanup,
                release_follows=release_follows or cleanup or check_press is not None,
            )

        write_operation = None
        if backend is not None:
            write_operation = bluez_write
        elif link.proxy is not None and response:
            write_operation = proxy_write
        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            cancel_event=cancel,
            response=response,
            characteristic=link.writer,
            expected_client=link.client,
            before_write=admit,
            settle_write=True,
            write_timeout=None if write_operation is proxy_write else transport.IO_TIMEOUT,
            track_command_write=not cleanup,
            on_submit=submit if write_operation is None else None,
            on_write=on_write,
            write_operation=write_operation,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1:
            raise self.not_supported("repeated raw writes")
        await self._write(
            self._connected_link(), command, cancel_event or self._coordinator.cancel_command
        )

    async def _release(self, link: transport.Link) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        cancel = asyncio.Event()
        for offset in app.RELEASE_OFFSETS_MS:
            await asyncio.sleep(max(0, started + offset / 1000 - loop.time()))
            self._require_current(link, release=True)
            try:
                await self._write(link, app.RELEASE, cancel, cleanup=True)
            except BleakError, OSError, TimeoutError:
                if offset == app.RELEASE_OFFSETS_MS[-1]:
                    raise
        self._require_current(link)
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def _press(
        self,
        frame: bytes,
        duration_ms: int | None = None,
        *,
        on_press: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        second_press_ms: int | None = None,
    ) -> None:
        link = self._connected_link()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        caller_is_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000 if duration_ms is not None else None
        submitted_at: float | None = None

        def check_press() -> None:
            now = loop.time()
            if (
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
                raise _PressEnded

        def submitted_key() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()
            if context is not None:
                context.hold_owns_release = True
            if on_press is not None:
                on_press()

        async def release() -> None:
            if submitted_at is None:
                return
            try:
                await self._release(link)
            except (BleakError, OSError, TimeoutError) as err:
                error = (
                    err
                    if isinstance(err, BedNotConnectedError)
                    and err.translation_key == transport.UNCONFIRMED
                    else BedNotConnectedError(transport.UNCONFIRMED)
                )
                if context is not None:
                    context.hold_cleanup_error = error
                if error is err:
                    raise
                raise error from err
            finally:
                if link.fenced:
                    await self._close_unanswered()

        async def refresh() -> None:
            repeats = (duration_ms + app.REFRESH_MS - 1) // app.REFRESH_MS if duration_ms else 1
            for _ in range(repeats):
                check_press()
                await self._write(
                    link, frame, cancel, check_press=check_press, on_submit=submitted_key,
                    on_write=on_write,
                )
                if second_press_ms is not None and submitted_at is not None:
                    await asyncio.sleep(max(0, submitted_at + second_press_ms / 1000 - loop.time()))
                    await self._write(
                        link, frame, cancel, check_press=check_press, on_submit=submitted_key
                    )
                    return
                if deadline is None or submitted_at is None:
                    return
                tick = submitted_at + app.REFRESH_MS / 1000
                await asyncio.sleep(max(0, min(deadline, tick) - loop.time()))
                if loop.time() >= deadline:
                    return

        if cancel.is_set():
            note_frame_skipped()
            return
        async with self.releasing(release):
            ceiling = asyncio.timeout_at(deadline)
            try:
                async with ceiling:
                    await cancellable(refresh(), cancel, preserve_error=True)
            except _PressEnded:
                pass
            except TimeoutError:
                if not ceiling.expired():
                    raise

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported("this movement")
        await self._press(
            self._moves[control], self.leased_hold_ms(duration_ms), on_write=self._position_ended,
        )

    async def _tap(self, control: str) -> None:
        await self.hold_control(control, self._coordinator.motor_pulse_count * app.REFRESH_MS)

    async def move_head_up(self) -> None:
        await self._tap("back_up")

    async def move_head_down(self) -> None:
        await self._tap("back_down")

    async def move_feet_up(self) -> None:
        await self._tap("legs_up")

    async def move_feet_down(self) -> None:
        await self._tap("legs_down")

    async def stop_all(self) -> None:
        """Release a fenced press or interrupt a one-shot position."""
        if (link := self._link) is not None and link.fenced:
            await self._release(link)
            return
        if not self._position_may_run:
            return
        link = self._connected_link()
        frame = self._moves.get("section_a_up", self._moves["back_up"])
        cancel = asyncio.Event()
        try:
            await self._press_then_stop(
                lambda: self._write(link, frame, cancel, release_follows=True),
                lambda: self._release(link),
                repeat=True,
                interval_s=app.REFRESH_MS / 1000,
            )
        finally:
            if link.fenced:
                await self._close_unanswered()

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def preset_flat(self) -> None:
        await self._press(app.PRESETS["Flat"], on_press=self._position_started)

    async def preset_zero_g(self) -> None:
        await self._press(app.PRESETS["Zero gravity"], on_press=self._position_started)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._layout in app.ANTI_SNORE_LAYOUTS

    async def preset_anti_snore(self) -> None:
        if not self.supports_preset_anti_snore:
            raise self.not_supported("anti-snore position")
        await self._press(app.ANTI_SNORE, on_press=self._position_started)

    @property
    def supports_preset_reading(self) -> bool:
        return self._layout not in app.READING_EXCEPTIONS

    async def preset_reading(self) -> None:
        if not self.supports_preset_reading:
            raise self.not_supported("reading position")
        await self._press(app.READING, on_press=self._position_started)

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY.get(self._layout, ()))

    async def preset_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_recallable(memory_num):
            raise self.not_supported("this memory position")
        await self._press(app.MEMORY[self._layout][memory_num - 1], on_press=self._position_started)

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory programming")

    @property
    def _massage_group(self) -> int | None:
        return app.MASSAGE_GROUPS.get(self._layout)

    @property
    def supports_massage(self) -> bool:
        return self._massage_group is not None

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return self.supports_massage and self._massage_group != 7

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    @property
    def massage_mode_step_is_timer(self) -> bool:
        return True

    async def _standard_massage(self, frame: bytes, *, supported: bool) -> None:
        if not supported:
            raise self.not_supported("this massage control")
        if self._music_massage_active:
            if frame == app.MASSAGE_STOP:
                await self.stop_music_massage()
                return
            raise invalid("softide_335_stop_music_massage")
        restored = False
        if (
            self._frequency_restore_pending
            and self._model in app.FREQUENCY_RESTORE_MODELS
            and frame != app.MASSAGE_TIMER
        ):
            link = self._connected_link()
            cancel = self._coordinator.cancel_command
            await self._write(link, app.FREQUENCY_RESTORE, cancel)
            if cancel.is_set():
                return
            self._frequency_restore_pending = False
            restored = True
            await cancellable(asyncio.sleep(0.3), cancel)
            self._require_current(link)
        repeat_stop = (
            frame == app.MASSAGE_STOP
            and not restored
            and (
                self._layout in app.MASSAGE_TIMER_LAYOUTS
                or self._massage_group == 6
                or self._layout == "Peak"
            )
        )
        await self._press(frame, second_press_ms=600 if repeat_stop else None)

    async def massage_head_toggle(self) -> None:
        await self._standard_massage(
            app.MASSAGE_HEAD, supported=self.supports_head_massage_toggle_control
        )

    async def massage_foot_toggle(self) -> None:
        await self._standard_massage(app.MASSAGE_FOOT, supported=self.supports_massage)

    async def massage_off(self) -> None:
        await self._standard_massage(app.MASSAGE_STOP, supported=self.supports_massage)

    async def massage_mode_step(self) -> None:
        await self._standard_massage(app.MASSAGE_TIMER, supported=self.supports_massage)

    def _frequency_program_started(self) -> None:
        self._frequency_restore_pending = True

    async def start_frequency_program(self, frame: bytes) -> None:
        if self._massage_group != 2 or frame not in app.FREQUENCY_PROGRAMS.values():
            raise self.not_supported("this massage program")
        if self._music_massage_active:
            raise invalid("softide_335_stop_music_massage")
        await self._press(frame, on_press=self._frequency_program_started)

    async def start_music_massage(self, frame: bytes) -> None:
        if self._model not in app.MUSIC_MODELS or frame not in app.MUSIC_PROGRAMS.values():
            raise self.not_supported("this massage program")
        link = self._connected_link()
        cancel = self._coordinator.cancel_command
        if not self._music_massage_active:
            await self._write(link, app.PREPARE_PROGRAM, cancel)
            await cancellable(asyncio.sleep(0.3), cancel)
            first = app.MUSIC_PROGRAMS["Entertainment"]
            await self._write(link, first, cancel, on_write=partial(self._set_music_active, True))
            if frame == first:
                return
        await self._write(link, frame, cancel)

    async def stop_music_massage(self) -> None:
        if self._model not in app.MUSIC_MODELS:
            raise self.not_supported("music massage")
        await self._write(
            self._connected_link(),
            app.MUSIC_STOP,
            self._coordinator.cancel_command,
            on_write=partial(self._set_music_active, False),
        )

    def _set_music_active(self, active: bool) -> None:
        self._music_massage_active = active
        self._coordinator.save_app_state(self)

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {
            "frequency_restore_pending": self._frequency_restore_pending,
            "music_massage_active": self._music_massage_active,
            "heat_targets": dict(self._heat_targets),
            "heat_durations": dict(self._heat_durations),
            "heat_commanded_power": dict(self._heat_commanded_power),
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self._frequency_restore_pending = state.get("frequency_restore_pending") is True
        self._music_massage_active = (
            self._model in app.MUSIC_MODELS and state.get("music_massage_active") is True
        )
        if self._model in app.HEATING_MODELS:
            targets, durations = state.get("heat_targets"), state.get("heat_durations")
            commanded_power = state.get("heat_commanded_power")
            self._heat_commanded_power.clear()
            for zone, keys in heat.ZONES.items():
                target = targets.get(zone) if isinstance(targets, Mapping) else None
                duration = durations.get(zone) if isinstance(durations, Mapping) else None
                if type(target) is int and heat.MIN_TEMPERATURE <= target <= heat.MAX_TEMPERATURE:
                    self._heat_targets[zone] = target
                if (
                    type(duration) is int
                    and heat.MIN_MINUTES <= duration <= heat.MAX_MINUTES
                    and duration % heat.MIN_MINUTES == 0
                ):
                    self._heat_durations[zone] = duration
                self.forward_controller_state_updates(
                    keys.target(float(self._heat_targets.get(zone, heat.MIN_TEMPERATURE))),
                    keys.duration(self._heat_durations.get(zone, heat.MAX_MINUTES)),
                )
                if self._variant == "sfd1_p2":
                    power = (
                        commanded_power.get(zone) if isinstance(commanded_power, Mapping) else None
                    )
                    if type(power) is bool:
                        self._heat_commanded_power[zone] = power
                    self.forward_controller_state_update(
                        keys.power, self._heat_commanded_power.get(zone)
                    )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec | None] = []

        def add(key: str, label: str, frame: bytes, kind: Kind) -> None:
            buttons.append(
                catalog_button(
                    f"softide_335_{key}",
                    label,
                    partial(_key, frame, preset=kind is Kind.PRESET),
                    kind=kind,
                )
            )

        if self._layout not in app.MOVIE_EXCEPTIONS and self._model not in ("42", "53"):
            add("movie", "Movie", app.MOVIE, Kind.PRESET)
        if self._layout == "S Teener":
            add("reclined_reading", "Reclined reading", app.READING, Kind.PRESET)
            add("upright_reading", "Upright reading", app.MUSIC_MODE, Kind.PRESET)
        if light := app.LIGHT_LABELS.get(self._layout):
            add("light", light, app.LIGHT_TOGGLE, Kind.LIGHT)
        if self._massage_group in (3, 4):
            add("head_foot_massage", "Head and foot massage", app.MASSAGE_BOTH, Kind.MASSAGE)
        if self._layout in app.SOOTHING_LAYOUTS:
            add("soothing", "Soothing mode", app.SOOTHING_MODE, Kind.MASSAGE)
        if self._layout in app.MUSIC_MODE_LAYOUTS:
            add("music_mode", "Music massage mode", app.MUSIC_MODE, Kind.MASSAGE)
        if self._massage_group == 2:
            buttons.extend(
                massage_button(
                    f"softide_335_frequency_{index}",
                    label,
                    partial(_frequency, frame),
                )
                for index, (label, frame) in enumerate(app.FREQUENCY_PROGRAMS.items(), 1)
            )
        if self._model in app.MUSIC_MODELS:
            buttons.extend(
                massage_button(
                    f"softide_335_music_{index}",
                    f"{label} music massage",
                    partial(_music, frame),
                )
                for index, (label, frame) in enumerate(app.MUSIC_PROGRAMS.items(), 1)
            )
            buttons.append(
                massage_button(
                    "softide_335_stop_music",
                    "Stop music massage",
                    _stop_music,
                )
            )
        if self._yoga:
            buttons.append(
                catalog_button(
                    "softide_335_start_yoga",
                    "Yoga program",
                    _yoga,
                    kind=Kind.PRESET,
                )
            )
        if self._model in app.WAIST_CARE_MODELS:
            buttons.extend(
                (
                    catalog_button(
                        "softide_335_start_waist_care",
                        "Waist care",
                        _waist_care,
                        kind=Kind.PRESET,
                    ),
                    catalog_button(
                        "softide_335_end_waist_care",
                        "End waist care and flatten",
                        _end_waist_care,
                        kind=Kind.PRESET,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                        confirmed_press_fn=_end_waist_care,
                    ),
                )
            )
        if self._model in app.HEATING_MODELS and self._variant == "sfd1_p1":
            buttons.append(
                catalog_button(
                    "softide_335_refresh_heat",
                    "Refresh heating status",
                    _refresh_heat,
                    kind=Kind.CLIMATE,
                    diagnostic=True,
                    inspection=True,
                    cancel_movement=False,
                )
            )
        return unique_buttons(buttons)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self._massage_group not in (4, 5):
            return ()
        return (
            ControllerSelectSpec(
                "softide_335_massage_mode",
                "softide_335_massage_mode",
                _MASSAGE_MODE,
                tuple(app.MASSAGE_MODES),
                _massage_mode,
                card=CARD_MASSAGE,
            ),
        )

    async def select_massage_mode(self, value: str) -> None:
        if self._massage_group not in (4, 5) or value not in app.MASSAGE_MODES:
            raise self.not_supported("this massage mode")
        with self.sent_state(_MASSAGE_MODE(value)):
            await self._press(app.MASSAGE_MODES[value])

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = []
        if self._layout in app.MASSAGE_TIMER_LAYOUTS:
            specs.append(
                massage_timer_sensor_spec(
                    "softide_335_massage_timer",
                    "softide_timer",
                    MASSAGE_TIMER_MINUTES,
                    card=CARD_MASSAGE_TIMER,
                )
            )
        if self._model in app.HEATING_MODELS and self._variant == "sfd1_p1":
            specs.extend(heat.remaining_spec(zone) for zone in heat.ZONES)
        return tuple(specs)

    @property
    def controller_temperature_specs(self) -> tuple[ControllerTemperatureSpec, ...]:
        if self._model not in app.HEATING_MODELS:
            return ()
        return tuple(
            heat.temperature_spec(zone, partial(_set_temperature, zone)) for zone in heat.ZONES
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self._model not in app.HEATING_MODELS:
            return ()
        return tuple(
            heat.timer_spec(zone, partial(_set_heat_duration, zone)) for zone in heat.ZONES
        )

    async def _query_heat(self, link: transport.Link, cancel: asyncio.Event) -> None:
        waist, foot = app.HEAT_QUERIES
        await self._write(link, waist, cancel)
        await cancellable(asyncio.sleep(1), cancel)
        await self._write(link, foot, cancel)

    async def refresh_heat(self) -> None:
        if self._model not in app.HEATING_MODELS or self._variant != "sfd1_p1":
            raise self.not_supported("heating feedback")
        await self._query_heat(self._connected_link(), self._coordinator.cancel_command)

    async def _set_heat_power(
        self,
        link: transport.Link,
        zone: wire.SoftideHeatZone,
        power: bool,
        temperature: int,
        timer: tuple[int, int],
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        keys = heat.ZONES[zone]

        def remember() -> None:
            self._heat_reported.pop(zone, None)
            self._heat_targets[zone] = temperature
            if self._variant == "sfd1_p2":
                self._heat_commanded_power[zone] = power
            self._coordinator.save_app_state(self)

        with self.sent_state(
            keys.power(power),
            keys.target(float(temperature)),
            keys.actual(None),
            keys.remaining(None if power else 0),
            is_current=link.is_current,
        ):
            await self._write(
                link,
                wire.softide_heat_set(zone, power, temperature, *timer, 0),
                cancel,
                on_submit=on_submit,
                on_write=remember,
            )

    async def set_heat(
        self,
        zone: wire.SoftideHeatZone,
        power: bool | None = None,
        target: float | None = None,
        *,
        minutes: float | None = None,
    ) -> None:
        if self._model not in app.HEATING_MODELS:
            raise self.not_supported("heating")
        if target is not None and (
            not math.isfinite(target)
            or target != int(target)
            or not heat.MIN_TEMPERATURE <= target <= heat.MAX_TEMPERATURE
        ):
            raise invalid("softide_335_heat_temperature")
        if minutes is not None and (
            not math.isfinite(minutes)
            or not heat.MIN_MINUTES <= minutes <= heat.MAX_MINUTES
            or minutes % heat.MIN_MINUTES
        ):
            raise invalid("softide_335_heat_duration")
        link = self._connected_link()
        cancel = self._coordinator.cancel_command
        keys = heat.ZONES[zone]
        current_power = (
            self._heat_commanded_power.get(zone) is True
            if self._variant == "sfd1_p2"
            else self._coordinator.controller_state.get(keys.power) is True
        )
        temperature = (
            int(target)
            if target is not None
            else self._heat_targets.get(
                zone,
                heat.MIN_TEMPERATURE,
            )
        )
        duration = (
            int(minutes)
            if minutes is not None
            else self._heat_durations.get(
                zone,
                heat.MAX_MINUTES,
            )
        )
        reported = self._heat_reported.get(zone)
        time_to_send = (
            reported.remaining_minutes
            if minutes is None
            and current_power
            and reported is not None
            and reported.remaining_minutes > 0
            else duration
        )
        hours, minute = divmod(time_to_send, 60)
        if target is not None:

            def remember_target() -> None:
                self._heat_targets[zone] = temperature

            with self.sent_state(keys.target(float(temperature)), is_current=link.is_current):
                await self._write(
                    link,
                    wire.softide_heat_set(
                        zone,
                        current_power,
                        temperature,
                        hours,
                        minute,
                        1,
                    ),
                    cancel,
                    on_write=remember_target,
                )
        if minutes is not None:

            def remember_duration() -> None:
                self._heat_durations[zone] = duration

            with self.sent_state(keys.duration(duration), is_current=link.is_current):
                await self._write(
                    link,
                    wire.softide_heat_set(
                        zone,
                        current_power,
                        temperature,
                        hours,
                        minute,
                        2,
                    ),
                    cancel,
                    on_write=remember_duration,
                )
        if power is not None:
            await self._set_heat_power(link, zone, power, temperature, (hours, minute), cancel)

    async def _program_ticks(
        self,
        link: transport.Link,
        cancel: asyncio.Event,
        period: float,
        steps: Iterable[tuple[int, bytes]],
    ) -> None:
        loop = asyncio.get_running_loop()
        start = loop.time()
        for tick, frame in steps:
            due = start + tick * period
            await asyncio.sleep(max(0, due - loop.time()))
            if cancel.is_set():
                return
            if loop.time() < due + period:
                await self._write(link, frame, cancel)

    async def start_yoga(self) -> None:
        if not self._yoga:
            raise self.not_supported("yoga program")
        link = self._connected_link()
        cancel = self._coordinator.cancel_command
        fast = self._variant == "sfd1_p2"
        first_tick, end_tick, period = (6, 672, 0.06) if fast else (2, 135, 0.3)
        frame = (
            app.YOGA_COMPOSITE_MOVE if self._model in app.YOGA_COMPOSITE_MODELS else app.YOGA_MOVE
        )
        steps = ((0, app.PREPARE_PROGRAM), *((tick, frame) for tick in range(first_tick, end_tick)))
        await cancellable(
            self._program_ticks(link, cancel, period, steps), cancel, preserve_error=True
        )

    async def _set_waist_care_heat(
        self,
        link: transport.Link,
        enabled: bool,
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        await self._set_heat_power(
            link,
            "waist",
            enabled,
            36,
            (dt_util.now().hour, 15),
            cancel,
            on_submit=on_submit,
        )

    async def start_waist_care(self) -> None:
        if self._model not in app.WAIST_CARE_MODELS:
            raise self.not_supported("waist care")
        link = self._connected_link()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        end = loop.time() + 900
        heat_submitted = False

        def mark_heat_submitted() -> None:
            nonlocal heat_submitted
            heat_submitted = True

        async def clear_heat() -> None:
            nonlocal heat_submitted
            if heat_submitted:
                # This power setting still takes effect after the program is cancelled.
                with command_frames_counted():
                    await self._set_waist_care_heat(link, False, asyncio.Event())
                heat_submitted = False

        async def run() -> None:
            if self._model in app.HEATING_MODELS:
                await self._set_waist_care_heat(link, True, cancel, on_submit=mark_heat_submitted)
                await asyncio.sleep(1)
            steps = (
                (tick, app.PREPARE_PROGRAM if tick == 1 else app.WAIST_CARE_MOVE)
                for tick in range(101)
            )
            await self._program_ticks(link, cancel, 0.3, steps)
            await asyncio.sleep(max(0, end - loop.time()))
            await clear_heat()
            await asyncio.sleep(0.8)
            await self._write(link, app.PRESETS["Flat"], cancel, on_submit=self._position_started)

        async with self.releasing(clear_heat):
            await cancellable(run(), cancel, preserve_error=True)

    async def end_waist_care(self) -> None:
        if self._model not in app.WAIST_CARE_MODELS:
            raise self.not_supported("waist care")
        link = self._connected_link()
        cancel = self._coordinator.cancel_command
        with_heat = self._model in app.HEATING_MODELS
        if with_heat:
            await cancellable(asyncio.sleep(1), cancel)
            await self._set_waist_care_heat(link, False, cancel)
        await cancellable(asyncio.sleep(1 if with_heat else 2), cancel)
        await self._write(link, app.PRESETS["Flat"], cancel, on_submit=self._position_started)
        if with_heat:
            await cancellable(asyncio.sleep(1), cancel)
            await self._set_waist_care_heat(link, False, cancel)


async def _tap(control: str, controller: BedController) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller._tap(control)


async def _key(frame: bytes, controller: BedController, *, preset: bool) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller._press(frame, on_press=controller._position_started if preset else None)


async def _frequency(frame: bytes, controller: BedController) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.start_frequency_program(frame)


async def _music(frame: bytes, controller: BedController) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.start_music_massage(frame)


async def _stop_music(controller: BedController) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.stop_music_massage()


async def _massage_mode(controller: BedController, value: str) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.select_massage_mode(value)


async def _set_temperature(
    zone: wire.SoftideHeatZone,
    controller: BedController,
    power: bool | None,
    target: float | None,
) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.set_heat(zone, power, target)


async def _set_heat_duration(
    zone: wire.SoftideHeatZone,
    controller: BedController,
    minutes: float,
) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.set_heat(zone, minutes=minutes)


async def _refresh_heat(controller: BedController) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.refresh_heat()


async def _yoga(controller: BedController) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.start_yoga()


async def _waist_care(controller: BedController) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.start_waist_care()


async def _end_waist_care(controller: BedController) -> None:
    assert isinstance(controller, Softide335Controller)
    await controller.end_waist_care()


async def build_controller(ctx: BuildContext) -> Softide335Controller:
    """Build the selected profile without treating discovery metadata as identity."""
    name = ctx.data.get(CONF_BLE_DEVICE_NAME)
    variant = ctx.variant
    model = ctx.data.get(CONF_PRODUCT_TYPE, app.DEFAULT_MODEL)
    if (
        variant is None
        or variant not in app.ROUTES
        or not isinstance(model, str)
        or model not in app.MODEL_CHOICES
    ):
        raise BedNotConnectedError(transport.RECEIVER_ERROR)
    return Softide335Controller(
        ctx.coordinator,
        variant,
        name if isinstance(name, str) else None,
        model,
        ctx.data.get(app.CONF_YOGA) is True,
    )
