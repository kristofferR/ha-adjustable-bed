"""Aeroflex's write-only, selected-peer motion over the Richmat RAW codec."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from ...command_scheduler import current_command_context, note_frame_skipped
from ...errors import BedNotConnectedError
from ...profiles.aeroflex import (
    AEROFLEX,
    HOLD_CEILING_MS,
    MAX_REFRESHES,
    REFRESH_MS,
    SCAN_NAME,
    confirmed_address,
    valid_layout,
)
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..entity_specs import MotorControlSpec
from .controller import RichmatProfileController

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ...profiles.richmat import Button
    from ..builder import BuildContext

_TRANSPORT = AEROFLEX.transport(0)


class _RefreshWindowEnded(Exception):
    """The next movement frame missed its submission deadline."""


def resolve_writer(client: BleakClient, address: str) -> BleakGATTCharacteristic:
    """Resolve one exact writer in its parent service on the selected peer."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError("aeroflex_receiver")
    services = [
        service for service in client.services if service.uuid.lower() == _TRANSPORT.service_uuid
    ]
    if len(services) != 1:
        raise BedNotConnectedError("aeroflex_receiver")
    writers = [char for char in services[0].characteristics if char.uuid.lower() == _TRANSPORT.write_uuid]
    if len(writers) != 1 or "write-without-response" not in writers[0].properties:
        raise BedNotConnectedError("aeroflex_receiver")
    return writers[0]


def require_name(name: str | None) -> None:
    if name is None or SCAN_NAME not in name:
        raise BedNotConnectedError("aeroflex_receiver")


async def _timed_motion(
    controller: BedController, up: bool, duration_ms: int, *, buttons: tuple[Button, Button]
) -> None:
    await require_controller(controller, AeroflexController)._run_motion(
        buttons[0 if up else 1], duration_ms=duration_ms
    )


class AeroflexController(RichmatProfileController):
    """Refresh a movement on its original connection until the hold ends."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, AEROFLEX, char_uuid=_TRANSPORT.write_uuid, write_with_response=False)

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        back, legs = super().motor_control_specs[:2]
        return (
            replace(
                back, stop_scope="side",
                timed_move_fn=partial(_timed_motion, buttons=("head_up", "head_down")),
            ),
            replace(
                legs, stop_scope="side",
                timed_move_fn=partial(_timed_motion, buttons=("feet_up", "feet_down")),
            ),
            MotorControlSpec(
                key="head_feet",
                translation_key="head_feet",
                open_fn=lambda ctrl: require_controller(ctrl, AeroflexController)._move("head_feet_up"),
                close_fn=lambda ctrl: require_controller(ctrl, AeroflexController)._move("head_feet_down"),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                stop_scope="side",
                timed_move_fn=partial(_timed_motion, buttons=("head_feet_up", "head_feet_down")),
            ),
        )

    async def _move(self, button: Button) -> None:
        await self._run_motion(button)

    async def _run_motion(self, button: Button, *, duration_ms: int | None = None) -> None:
        leased = self.leased_hold_refreshes(REFRESH_MS)
        if leased is None and duration_ms is None:
            await self.write_command(self._build_command(self._code(button)))
            return

        if leased is not None:
            # Lease expiry signals the command event without cancelling its
            # task. Interrupt even a refresh still awaiting the BLE backend.
            await cancellable(
                self._refresh(button, min(leased, MAX_REFRESHES)),
                self._coordinator.cancel_command,
            )
            return

        assert duration_ms is not None
        duration_ms = min(duration_ms, HOLD_CEILING_MS)
        deadline = asyncio.get_running_loop().time() + duration_ms / 1000
        timeout = asyncio.timeout_at(deadline)
        try:
            async with timeout:
                await self._refresh(
                    button, min(duration_ms // REFRESH_MS, MAX_REFRESHES), deadline=deadline,
                )
        except TimeoutError:
            if not timeout.expired():
                raise

    async def _refresh(
        self, button: Button, repeat_count: int, *, deadline: float | None = None,
    ) -> None:
        original = self.client
        context = current_command_context()
        loop = asyncio.get_running_loop()

        def admit_refresh() -> None:
            # Renewals update the deadline in place. The timer callback can
            # still be pending when a previous GATT write returns.
            expires_at = deadline
            if expires_at is None and context is not None:
                expires_at = context.hold_deadline
            if expires_at is not None and loop.time() >= expires_at:
                note_frame_skipped()
                raise _RefreshWindowEnded

        # The app's first periodic dispatch is one tick after the press.
        try:
            await asyncio.sleep(REFRESH_MS / 1000)
        except asyncio.CancelledError:
            note_frame_skipped()
            raise
        if original is None or original is not self.client:
            note_frame_skipped()
            raise BedNotConnectedError("aeroflex_receiver")
        try:
            await self.write_command(
                self._build_command(self._code(button)),
                repeat_count=repeat_count,
                on_submit=admit_refresh,
            )
        except _RefreshWindowEnded:
            return

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
        *,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        client = self.client
        if client is None or not confirmed_address(self._coordinator.entry.data, self._coordinator.address):
            raise BedNotConnectedError("aeroflex_receiver")
        writer = resolve_writer(client, self._coordinator.address)
        await self._write_gatt_with_retry(
            _TRANSPORT.write_uuid,
            command,
            repeat_count=min(repeat_count, MAX_REFRESHES),
            repeat_delay_ms=REFRESH_MS,
            cancel_event=cancel_event,
            characteristic=writer,
            expected_client=client,
            response=False,
            wall_clock_pacing=AEROFLEX.pace_from_write_start,
            on_submit=on_submit,
        )


async def build_controller(ctx: BuildContext) -> AeroflexController:
    if not valid_layout(ctx.data) or not confirmed_address(ctx.data, ctx.coordinator.address):
        raise BedNotConnectedError("aeroflex_receiver")
    if ctx.client is not None:
        require_name(ctx.live_device_name)
        resolve_writer(ctx.client, ctx.coordinator.address)
    return AeroflexController(ctx.coordinator)
