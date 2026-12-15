"""CHEERS Smart Bed storage lift with same-link directional release."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from ..codec import ascii_io as codec
from ..command_scheduler import current_command_context, note_frame_skipped, note_write_not_counted
from ..const import CONF_PRODUCT_TYPE
from ..errors import BedNotConnectedError, failed, invalid
from ..execution import ExecutionCapabilities
from ..profiles import cheers_smart_bed as app
from .base import BedController
from .entity_specs import ControllerMotorHoldSpec, MotorControlSpec

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_WRITE_TIMEOUT: Final = 1.0
_CONTROLS: Final = {f"lift_{direction}": direction for direction in codec.DIRECTIONS}


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    response: bool
    generation: int


def resolve_writer(client: BleakClient, address: str) -> BleakGATTCharacteristic:
    """Resolve the unique writable control role on the selected receiver."""
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("cheers_smart_bed_writer")
    writers = [
        characteristic
        for service in client.services
        if service.uuid == app.SERVICE_UUID
        for characteristic in service.characteristics
        if characteristic.uuid == app.WRITE_UUID
    ]
    if len(writers) != 1 or not {"write", "write-without-response"}.intersection(
        writers[0].properties,
    ):
        raise BedNotConnectedError("cheers_smart_bed_writer")
    return writers[0]


async def initialize_selection(client: BleakClient, address: str, *, delay_ms: int) -> None:
    """Initialize 5-Star Mattress during setup without moving the lift."""
    await asyncio.sleep(delay_ms / 1000)
    if not client.is_connected:
        raise BedNotConnectedError
    writer = resolve_writer(client, address)
    async with asyncio.timeout(_WRITE_TIMEOUT):
        await client.write_gatt_char(
            writer, codec.initialize(), response="write-without-response" not in writer.properties
        )
        note_write_not_counted()


class CheersSmartBedController(BedController):
    """One selected receiver and one pair of directional controls."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        moving_part: str,
        profile: app.Profile = app.DEFAULT,
    ) -> None:
        super().__init__(coordinator)
        self._moving_part = moving_part
        self._profile = profile
        self._link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return app.WRITE_UUID

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        up, down = _CONTROLS
        return (
            MotorControlSpec(
                "lift",
                self._moving_part,
                lambda ctrl: ctrl.hold_control(up, app.TAP_MS),
                lambda ctrl: ctrl.hold_control(down, app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=app.TAP_MS),
                timed_move_fn=lambda ctrl, raise_motor, ms: ctrl.hold_control(
                    up if raise_motor else down,
                    ms,
                ),
            ),
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(_CONTROLS)

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        writer = resolve_writer(client, session.address)
        # DCloud leaves Android's initial write type in effect. Android uses a
        # command if that property is present, including when both are present.
        link = self._link = _Link(
            client,
            writer,
            "write-without-response" not in writer.properties,
            self._coordinator.connection_generation,
        )
        if (delay := self._profile.initialize_delay_ms) is not None:
            try:
                await asyncio.sleep(delay / 1000)
                await self._write(link, codec.initialize(), asyncio.Event(), command_frame=False)
            except Exception, asyncio.CancelledError:
                if self._link is link:
                    self._link = None
                raise

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if command == codec.initialize():
            return {"redacted": True, "length": len(command), "action": "Session initialization"}
        return super()._format_command_trace_payload(command)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        """This route starts up without reads or subscriptions."""
        return True

    def on_disconnect(self) -> None:
        self._link = None

    def _require_current(self, link: _Link) -> None:
        if (
            self._link is not link
            or self.client is not link.client
            or not link.client.is_connected
            or self._coordinator.connection_generation != link.generation
            or self._coordinator.controller is not self
        ):
            raise BedNotConnectedError

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        command_frame: bool,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        deadline = asyncio.get_running_loop().time() + _WRITE_TIMEOUT
        async with asyncio.timeout_at(deadline):
            await self._write_gatt_with_retry(
                app.WRITE_UUID,
                frame,
                cancel_event=cancel,
                response=link.response,
                characteristic=link.writer,
                expected_client=link.client,
                before_write=lambda: self._require_current(link),
                on_submit=on_submit,
                settle_write=True,
                write_deadline=deadline,
                track_command_write=command_frame,
            )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in _CONTROLS:
            raise self.not_supported(control)
        if not 1 <= duration_ms <= app.HOLD_LIMIT_MS:
            raise invalid("cheers_smart_bed_hold_duration", limit=app.HOLD_LIMIT_MS)
        if self._coordinator.has_failed_hold_release:
            raise failed("bed_stop_unconfirmed")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        direction = _CONTROLS[control]
        release_frame = codec.output(direction, active=False)
        link = self._link
        if link is None:
            raise BedNotConnectedError
        self._require_current(link)

        context = current_command_context()
        cancel = self._coordinator.cancel_command
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if context is not None:
                context.hold_owns_release = True

        async def retry_release() -> None:
            try:
                self._require_current(link)
                await self._write(link, release_frame, asyncio.Event(), command_frame=False)
            except Exception as err:
                raise BedNotConnectedError("bed_stop_unconfirmed") from err

        async def release() -> None:
            if not submitted:
                return
            try:
                await asyncio.sleep(app.RELEASE_DELAY_MS / 1000)
                await self._write(link, release_frame, asyncio.Event(), command_frame=False)
            except Exception as err:
                self._coordinator.retain_failed_hold_release(retry_release)
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            delay = self._profile.press_delay_ms[direction]
            if delay:
                try:
                    async with asyncio.timeout(delay / 1000):
                        await cancel.wait()
                except TimeoutError:
                    pass
            elif delay is None:
                # The 1.3.0 app queues Down with an omitted timer delay.
                await asyncio.sleep(0)
            if cancel.is_set():
                note_frame_skipped()
                return
            await self._write(
                link,
                codec.output(direction, active=True),
                cancel,
                command_frame=True,
                on_submit=mark_submitted,
            )
            if submitted:
                try:
                    async with asyncio.timeout(self.leased_hold_ms(duration_ms) / 1000):
                        await cancel.wait()
                except TimeoutError:
                    pass

    async def stop_all(self) -> None:
        """The scheduler cancels the active hold and lets it release its own output."""

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    async def move_head_up(self) -> None:
        raise self.not_supported("independent bed sections")

    move_head_down = move_back_up = move_back_down = move_head_up
    move_legs_up = move_legs_down = move_feet_up = move_feet_down = move_head_up
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def preset_flat(self) -> None:
        raise self.not_supported("flat preset")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    program_memory = preset_memory


async def build_controller(ctx: BuildContext) -> CheersSmartBedController:
    if ctx.variant == app.FIVE_STAR:
        return CheersSmartBedController(ctx.coordinator, app.STORAGE_PLATFORM, app.FIVE_STAR_STORAGE)
    if ctx.variant == app.STORAGE_101:
        return CheersSmartBedController(
            ctx.coordinator, app.STORAGE_PLATFORM, app.AUTHENTICATED_STORAGE
        )
    moving_part = ctx.data.get(CONF_PRODUCT_TYPE)
    if not isinstance(moving_part, str) or moving_part not in app.MOVING_PARTS:
        moving_part = app.STORAGE_PLATFORM
    return CheersSmartBedController(ctx.coordinator, moving_part)
