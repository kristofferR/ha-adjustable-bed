"""Softide 3.3.5 controls and original-link key release."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...address_lock import async_get_connect_lock
from ...bluetooth_transport import client_source, esphome_backend
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
)
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError
from ...profiles import softide_335 as app
from ..base import BedController
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from ..entity_specs import ControllerMotorHoldSpec, MotorControlSpec
from . import softide_335_link as transport

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ...execution import ExecutionCapabilities
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


_LOGGER = logging.getLogger(__name__)


class _PressEnded(Exception):
    """This key can no longer be sent within its admitted press."""


class Softide335Controller(BedController):
    """Run a single key at a time on the explicitly selected receiver."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        variant: str,
        receiver_name: str | None,
        model: str = app.DEFAULT_MODEL,
    ) -> None:
        super().__init__(coordinator)
        self._variant = variant
        self._receiver_name = receiver_name
        self._model = model
        self._link: transport.Link | None = None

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
    def supports_motor_control(self) -> bool:
        return self._model not in app.PRESET_ONLY_MODELS

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVEMENT) if self.supports_motor_control else ()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self.supports_motor_control:
            return ()
        return tuple(
            replace(
                spec,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up",
                    f"{spec.key}_down",
                    stop_scope="side",
                    press_hold_ms=None,
                ),
            )
            for spec in super().motor_control_specs
            if spec.key in ("back", "legs")
        )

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

    async def async_resume_session(self) -> None:
        self._connected_link()

    def on_disconnect(self) -> None:
        self._link = None

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """The command path does not depend on notification delivery."""

    async def stop_notify(self) -> None:
        """No subscription is needed for the exposed controls."""

    def _require_current(self, link: transport.Link) -> None:
        if link.fenced:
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

    async def _proxy_response(
        self,
        link: transport.Link,
        frame: bytes,
        submit: Callable[[], None],
    ) -> None:
        """Keep the address fenced until this write replies or its original proxy closes."""
        from aioesphomeapi.core import BluetoothGATTAPIError

        proxy, peer = esphome_backend(link.client), link.proxy
        assert peer is not None
        address_lock = async_get_connect_lock(self._coordinator.hass, self._coordinator.address)
        if proxy is None or not peer.matches(proxy):
            raise BedNotConnectedError(transport.RECEIVER_ERROR)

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

        if not address_lock.reserve_proxy_write(confirm_disconnect):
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
            try:
                async with asyncio.timeout(transport.IO_TIMEOUT):
                    await address_lock.async_confirm_proxy_disconnect()
            except BleakError, OSError, TimeoutError:
                _LOGGER.debug("Could not confirm closure of the Softide proxy link", exc_info=True)
            raise BedNotConnectedError(transport.UNCONFIRMED) from err

    async def _write(
        self,
        link: transport.Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        check_press: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        cleanup: bool = False,
    ) -> None:
        def admit() -> None:
            self._require_current(link)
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
                response=link.response,
                admit=admit,
                on_submit=on_submit,
                retry_in_progress=False,
                track_command_write=not cleanup,
            )

        async def proxy_write(outbound: bytes) -> None:
            await self._proxy_response(link, outbound, submit)

        write_operation = None
        if backend is not None:
            write_operation = bluez_write
        elif link.proxy is not None and link.response:
            write_operation = proxy_write
        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            cancel_event=cancel,
            response=link.response,
            characteristic=link.writer,
            expected_client=link.client,
            before_write=admit,
            settle_write=True,
            write_timeout=None if write_operation is proxy_write else transport.IO_TIMEOUT,
            track_command_write=not cleanup,
            on_submit=submit if write_operation is None else None,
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
            self._require_current(link)
            try:
                await self._write(link, app.RELEASE, cancel, cleanup=True)
            except BleakError, OSError, TimeoutError:
                if link.fenced or offset == app.RELEASE_OFFSETS_MS[-1]:
                    raise
        self._require_current(link)
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def _press(self, frame: bytes, duration_ms: int | None = None) -> None:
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

        async def refresh() -> None:
            repeats = (duration_ms + app.REFRESH_MS - 1) // app.REFRESH_MS if duration_ms else 1
            for _ in range(repeats):
                check_press()
                await self._write(
                    link, frame, cancel, check_press=check_press, on_submit=submitted_key
                )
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
        await self._press(app.MOVEMENT[control], self.leased_hold_ms(duration_ms))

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
        """STOP cancels the active press; its release owns the original link."""

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def preset_flat(self) -> None:
        await self._press(app.PRESETS["Flat"])

    async def preset_zero_g(self) -> None:
        await self._press(app.PRESETS["Zero gravity"])

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory programming")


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
    )
