"""Manual DANDY HOME controls on an owner-confirmed Nordic UART receiver."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ..codec.okin_nframe import frame40
from ..command_scheduler import current_command_context, note_frame_skipped
from ..const import (
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from ..errors import BedNotConnectedError, setup_stopped
from ..profiles import dandy_home as profile
from .base import BedController
from .catalog_buttons import Kind, catalog_button
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..command_scheduler import CommandContext, StreamMember
    from ..coordinator import AdjustableBedCoordinator
    from ..execution import ExecutionCapabilities
    from .base import ControllerSession
    from .builder import BuildContext
    from .entity_specs import ControllerButtonSpec, MotorControlSpec


def select_writer(client: BleakClient | None, address: str) -> BleakGATTCharacteristic:
    """Resolve a unique ordinary writer on the actual selected receiver."""
    if client is None or not client.is_connected:
        raise BedNotConnectedError()
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("dandy_home_gatt")
    services = [service for service in client.services if service.uuid == NORDIC_UART_SERVICE_UUID]
    if len(services) == 1:
        writers = [
            char for char in services[0].characteristics if char.uuid == NORDIC_UART_WRITE_CHAR_UUID
        ]
        if len(writers) == 1 and "write-without-response" in writers[0].properties:
            return writers[0]
    raise BedNotConnectedError("dandy_home_gatt")


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    generation: int


async def build_controller(ctx: BuildContext) -> BedController:
    if not profile.confirmed_address(
        ctx.coordinator.address, ctx.data.get(CONF_DANDY_HOME_CONFIRMED_ADDRESS)
    ):
        raise setup_stopped("dandy_home_confirmation_required")
    return DandyHomeController(ctx.coordinator)


async def _timed_move(
    controller: BedController, up: bool, duration_ms: int, *, axis: str,
) -> None:
    assert isinstance(controller, DandyHomeController)
    await controller.move(axis, up, duration_ms / 1000)


async def _snooze(controller: BedController) -> None:
    assert isinstance(controller, DandyHomeController)
    await controller.recall("snooze")


class DandyHomeController(BedController):
    """Compose held axes and send releases within the originating BLE session."""

    @property
    def execution(self) -> ExecutionCapabilities:
        return profile.EXECUTION

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._stream: tuple[_Link, float] | None = None
        self._released: tuple[_Link, CommandContext] | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return NORDIC_UART_WRITE_CHAR_UUID

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 3

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        button = catalog_button(
            "snooze", "Snooze", _snooze, kind=Kind.PRESET, invalidates_position=True,
        )
        assert button is not None
        return (button,)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, timed_move_fn=partial(_timed_move, axis=spec.key))
            for spec in super().motor_control_specs if spec.key in profile.MOVEMENT
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        writer = select_writer(client, self._coordinator.address)
        self._link = _Link(client, writer, self._coordinator.connection_generation)

    def on_disconnect(self) -> None:
        self._link = None
        self._released = None

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and self._coordinator.connection_generation == link.generation
            and link.client.is_connected
        )

    def _require_link(self) -> _Link:
        if (link := self._link) is None or not self._current(link):
            raise BedNotConnectedError()
        return link

    async def async_validate_linked_readiness(self) -> None:
        self._require_link()

    async def _write(
        self, link: _Link, word: int, cancel: asyncio.Event, *, track: bool,
        deadline: float | None = None, allow_expiry: bool = False,
    ) -> None:
        loop = asyncio.get_running_loop()
        attempt_deadline = loop.time() + profile.REFRESH_S
        capped = deadline is not None and deadline <= attempt_deadline
        if capped:
            attempt_deadline = deadline

        def validate() -> None:
            if not self._current(link):
                raise BedNotConnectedError()
            if loop.time() >= attempt_deadline:
                raise GattWriteDeadlineExpired()

        # Bound the whole attempt, including a stalled backend, within one
        # refresh period. Let an already submitted write settle before STOP.
        try:
            validate()
            async with gatt_write_deadline(attempt_deadline):
                await self._write_gatt_with_retry(
                    link.writer.uuid, frame40(word), cancel_event=cancel, response=False,
                    characteristic=link.writer, expected_client=link.client, before_write=validate,
                    track_command_write=track,
                    settle_write=True, write_deadline=attempt_deadline,
                )
            validate()
        except GattWriteDeadlineExpired:
            # The scheduler retires members when the shared hold ends.
            if not (capped and allow_expiry):
                raise

    async def _release(self, link: _Link, *, track: bool = False) -> None:
        loop = asyncio.get_running_loop()
        start = loop.time()
        cancel = asyncio.Event()
        wrote = False
        last_error: Exception | None = None
        for offset in profile.STOP_OFFSETS_S:
            await asyncio.sleep(max(0, start + offset - loop.time()))
            if not self._current(link):
                if track and not wrote:
                    raise BedNotConnectedError()
                break
            try:
                await self._write(link, profile.STOP, cancel, track=track)
            except (BleakError, TimeoutError, ConnectionError) as err:
                last_error = err
            else:
                wrote = True
        if not wrote and last_error is not None:
            raise last_error
        if wrote and not track and (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            self._released = (link, context)

    async def stop_all(self) -> None:
        link = self._require_link()
        context = current_command_context()
        if context is not None and self._released is not None:
            released_link, owner = self._released
            if released_link is link and any(prior is owner for prior in context.preempted_contexts):
                note_frame_skipped()
                return
        await self._release(link, track=True)

    async def _wait_until(self, at: float, cancel: asyncio.Event) -> None:
        with suppress(TimeoutError):
            async with asyncio.timeout_at(at):
                await cancel.wait()

    async def move(self, axis: str, up: bool, duration_s: float) -> None:
        link = self._require_link()
        word = profile.MOVEMENT[axis][0 if up else 1]
        loop = asyncio.get_running_loop()
        start = loop.time()
        ceiling = self.execution.hold_ceiling_ms
        assert ceiling is not None
        deadline = start + min(duration_s, ceiling / 1000)
        cancel = self._coordinator.cancel_command
        async with self.releasing(lambda: self._release(link)):
            while loop.time() < deadline and not cancel.is_set():
                next_tick = loop.time() + profile.REFRESH_S
                await self._write(link, word, cancel, track=True, deadline=deadline)
                await self._wait_until(min(next_tick, deadline), cancel)

    @property
    def stream_tick_s(self) -> float:
        return profile.REFRESH_S

    @property
    def stream_deadline(self) -> float | None:
        return self._stream[1] if self._stream is not None else None

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        now = asyncio.get_running_loop().time()
        if self._stream is None:
            ceiling = self.execution.hold_ceiling_ms
            assert ceiling is not None
            self._stream = self._require_link(), now + ceiling / 1000
        link, deadline = self._stream
        word = 0
        for member in members:
            word |= profile.MOVEMENT[member.motor][0 if member.action == "up" else 1]
        # Changing the set of held axes never restarts the stock hold clock.
        await self._write(
            link, word, self._coordinator.cancel_command, track=True, deadline=deadline,
            allow_expiry=True,
        )

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...],
    ) -> None:
        # Membership changes trigger an immediate scheduler tick with the
        # current remaining axes. The last member leaves a burst to release_stream.
        return None

    async def release_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            await self._release(stream[0])

    async def recall(self, preset: str) -> None:
        """Keep the initial STOP and its two delayed attempts in stock wire order."""
        context = current_command_context()
        action_key = f"dandy_home:{preset}"
        if context is not None and context.replaced_action_key == action_key:
            note_frame_skipped()
            return
        link = self._require_link()
        word = profile.PRESETS[preset]
        if context is not None:
            context.active_action_key = action_key
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        first, second = profile.STOP_OFFSETS_S[1:]
        success = False

        async def write_at(offset: float, before: float, word: int) -> bool:
            await self._wait_until(start + offset, cancel)
            if cancel.is_set():
                note_frame_skipped()
                return False
            await self._write(
                link, word, cancel, track=word != profile.STOP, deadline=start + before,
            )
            return not cancel.is_set()

        async def stop_unfinished() -> None:
            if context is not None:
                context.active_action_key = None
            if not success:
                await self._release(link)

        async with self.releasing(stop_unfinished):
            if not await write_at(0, first, profile.STOP) or not await write_at(0, first, word):
                return
            if not await write_at(first, second, profile.STOP):
                return
            if not await write_at(second, profile.REFRESH_S, profile.STOP):
                return
            for index in range(1, profile.RECALL_WRITES):
                if not await write_at(index * profile.REFRESH_S, profile.RECALL_MAX_S, word):
                    return
            success = True

    async def move_back_up(self) -> None:
        await self.move("back", True, self.stream_tick_s)

    async def move_back_down(self) -> None:
        await self.move("back", False, self.stream_tick_s)

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self.move("legs", True, self.stream_tick_s)

    async def move_legs_down(self) -> None:
        await self.move("legs", False, self.stream_tick_s)

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_head_up(self) -> None:
        raise self.not_supported("separate head movement")

    async def move_head_down(self) -> None:
        raise self.not_supported("separate head movement")

    async def move_head_stop(self) -> None:
        raise self.not_supported("separate head movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("separate foot movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("separate foot movement")

    async def move_feet_stop(self) -> None:
        raise self.not_supported("separate foot movement")

    async def preset_flat(self) -> None:
        await self.recall("flat")

    async def preset_zero_g(self) -> None:
        await self.recall("zero_g")

    async def preset_memory(self, memory_num: int) -> None:
        key = f"memory_{memory_num}"
        if key not in profile.PRESETS:
            raise self.not_supported("memory slot")
        await self.recall(key)

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory programming")
