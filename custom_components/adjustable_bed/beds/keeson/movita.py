"""Movita single-write movement and session-bound release."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic

from ...codec import keeson as codec
from ...command_scheduler import (
    CommandContext,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
)
from ...errors import BedNotConnectedError
from ...profiles import movita as app
from ..builder import BuildContext
from ..cancellation import settled
from .controller import KeesonController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


WRITE_TIMEOUT: Final = 3.0


class _SessionChanged(ConnectionError):
    """The original BLE endpoint was lost before dispatch."""


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    write: BleakGATTCharacteristic


class MovitaController(KeesonController):
    def __init__(self, coordinator: AdjustableBedCoordinator, *, layout: str) -> None:
        if layout not in app.LAYOUTS:
            raise ValueError("Choose a Movita motor layout")
        super().__init__(coordinator, variant="base")
        self.profile = replace(app.PROFILE, tilt=layout != "2", lumbar=layout == "4")
        self._link: _Link | None = None

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return False

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def sequential_stop_on_current_link(self) -> bool:
        return True

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        raise self.not_supported("timed movement")

    def motor_pulse_settings(self) -> tuple[int, int]:
        return (1, 0)

    async def _step(self, word: int) -> None:
        raise self.not_supported("massage")

    @property
    def requires_notification_channel(self) -> bool:
        return False

    async def async_discover_capabilities(self) -> None:
        self._link = None
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Movita is disconnected")
        self._link = _Link(client, app.resolve_write(client.services))

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({codec.TRANSPORTS["base"].notify_uuid})

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """FFE0/FFE4 carries app state, which this profile does not consume."""

    async def stop_notify(self) -> None:
        """The motion subset has no subscription to remove."""

    def on_disconnect(self) -> None:
        self._link = None
        super().on_disconnect()

    def _current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _connection(self) -> _Link:
        link = self._link
        if link is None or not self._current(link):
            raise _SessionChanged("Movita BLE session changed")
        return link

    async def _write(
        self,
        link: _Link,
        command: bytes,
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        async with self._ble_lock:
            if cancel.is_set():
                note_frame_skipped()
                return
            if not self._current(link):
                raise _SessionChanged("Movita BLE session changed")
            self._record_command_trace(
                link.write.uuid, command, response=False, characteristic=link.write
            )
            if on_submit is not None:
                on_submit()
            async with asyncio.timeout(WRITE_TIMEOUT):
                await link.client.write_gatt_char(link.write, command, response=False)
            note_frame_written(cancel)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        cancel = self._coordinator.cancel_command if cancel_event is None else cancel_event
        await self._write(self._connection(), command, cancel)

    async def _release(
        self, link: _Link, *, on_submit: Callable[[], None] | None = None
    ) -> None:
        await self._write(
            link, self._build_command(codec.RELEASE), asyncio.Event(), on_submit=on_submit
        )

    def capture_stop(self) -> Callable[[], Awaitable[None]]:
        """Bind an explicit STOP to the write endpoint present at admission."""
        link = self._link

        async def stop() -> None:
            if link is None:
                raise BedNotConnectedError
            try:
                await settled(self._release(link))
            except _SessionChanged as err:
                raise BedNotConnectedError from err

        return stop

    async def _move_motor(self, motor: str, direction: bool | None) -> None:
        if (motor == "tilt" and not self.has_tilt_support) or (
            motor == "lumbar" and not self.has_lumbar_support
        ):
            raise self.not_supported(motor)
        if direction is None:
            await self.stop_all()
            return
        link = self._connection()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        submitted = False
        release_submitted_to_ble = False
        release_error: Exception | asyncio.CancelledError | None = None

        def mark_release_submitted() -> None:
            nonlocal release_submitted_to_ble
            release_submitted_to_ble = True

        async def release_submitted() -> None:
            nonlocal release_error
            # An interrupted write may already have reached the receiver.
            if release_submitted_to_ble:
                if release_error is not None:
                    raise release_error
                return
            if submitted:
                try:
                    await self._release(link, on_submit=mark_release_submitted)
                except (Exception, asyncio.CancelledError) as err:
                    release_error = err
                    raise
                if context is not None:
                    context.cleanup_stop_sent = True

        async def stop_on_original(_operation: CommandContext) -> None:
            try:
                await release_submitted()
            except _SessionChanged as err:
                raise BedNotConnectedError from err

        def mark_submitted() -> None:
            # A timeout can leave delivery uncertain once Bleak owns the write.
            nonlocal submitted
            submitted = True
            if context is not None:
                context.cleanup_stop_sent = False
                context.paired_abort_stop = stop_on_original

        command = self._build_command(app.MOTORS[motor][0 if direction else 1])
        async with self.releasing(release_submitted):
            await settled(self._write(link, command, cancel, on_submit=mark_submitted))

    async def stop_all(self) -> None:
        await self.capture_stop()()


async def build_controller(ctx: BuildContext) -> MovitaController:
    return MovitaController(ctx.coordinator, layout=ctx.variant or "")
