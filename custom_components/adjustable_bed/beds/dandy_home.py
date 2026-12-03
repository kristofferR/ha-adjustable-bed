"""Manual DANDY HOME controls on an owner-confirmed Nordic UART receiver."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final
from weakref import WeakSet

from bleak.exc import BleakError

from ..bluetooth_freshness import async_freshest_raw_advertisements
from ..codec.keeson import ALARM_QUERY
from ..codec.okin_nframe import frame40
from ..command_scheduler import current_command_context, note_frame_skipped
from ..const import (
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from ..errors import BedNotConnectedError, setup_stopped
from ..profiles import dandy_home as profile
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .cancellation import cancellable, settled
from .catalog_buttons import Kind, catalog_button
from .entity_specs import ControllerButtonSpec
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..command_scheduler import CommandContext, StreamMember
    from ..coordinator import AdjustableBedCoordinator
    from ..execution import ExecutionCapabilities
    from .base import ControllerSession
    from .builder import BuildContext
    from .entity_specs import MotorControlSpec

_ALARM_STATUS_BUTTON: Final = "dandy_home_alarm_status_refresh"
# Keep unresolved STOP state when the coordinator rebuilds its controller.
_UNRESOLVED_STOP: WeakSet[AdjustableBedCoordinator] = WeakSet()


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


async def _refresh_alarm_status(controller: BedController) -> None:
    await require_controller(controller, DandyHomeController).refresh_alarm_status()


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
        self._alarm_status: profile.Version6AlarmStatus | None = None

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
        return (button, ControllerButtonSpec(
            _ALARM_STATUS_BUTTON, "Refresh alarm status", _refresh_alarm_status, "mdi:refresh",
            cancel_movement=False, combine_sides=False, diagnostic=True,
            requires_live_connection=True,
        ))

    def controller_button_available(self, key: str) -> bool:
        if key != _ALARM_STATUS_BUTTON:
            return super().controller_button_available(key)
        link = self._link
        return link is not None and self._current(link) and self._alarm_reader(link) is not None

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, timed_move_fn=partial(_timed_move, axis=spec.key))
            for spec in super().motor_control_specs if spec.key in profile.MOVEMENT
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        self._alarm_status = None
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        writer = select_writer(client, self._coordinator.address)
        self._link = _Link(client, writer, self._coordinator.connection_generation)

    def on_disconnect(self) -> None:
        self._link = None
        self._released = None
        self._alarm_status = None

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

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        if self._alarm_status is None or self._link is None or not self._current(self._link):
            return {}
        return {"alarm_status": asdict(self._alarm_status)}

    def _alarm_reader(self, link: _Link) -> BleakGATTCharacteristic | None:
        if "write" not in link.writer.properties:
            return None
        readers = [
            char
            for service in link.client.services if service.uuid == NORDIC_UART_SERVICE_UUID
            for char in service.characteristics if char.uuid == NORDIC_UART_READ_CHAR_UUID
        ]
        if len(readers) != 1 or not {"notify", "indicate"}.intersection(readers[0].properties):
            return None
        return readers[0]

    def _advertises_version_6(self) -> bool:
        packets = async_freshest_raw_advertisements(
            self._coordinator.hass, self._coordinator.address,
        )
        return bool(packets) and all(
            profile.advertises_version_6(name, raw) for name, raw in packets
        )

    def _validate_alarm_route(self, link: _Link, reader: BleakGATTCharacteristic) -> None:
        if not self._current(link):
            raise BedNotConnectedError()
        if self._coordinator in _UNRESOLVED_STOP:
            raise BedNotConnectedError("bed_stop_unconfirmed")
        if self._alarm_reader(link) is not reader or not self._advertises_version_6():
            raise self.not_supported("alarm status for this receiver")

    async def refresh_alarm_status(self) -> None:
        link = self._require_link()
        self._alarm_status = None
        reader = self._alarm_reader(link)
        if reader is None:
            raise self.not_supported("alarm status for this receiver")
        self._validate_alarm_route(link, reader)
        cancel = self._coordinator.cancel_command
        timeout = profile.ALARM_QUERY_TIMEOUT_S
        reply = asyncio.get_running_loop().create_future()
        submitted = False

        def require_current() -> None:
            if not self._current(link):
                raise BedNotConnectedError()

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if not submitted or sender is not reader or not self._current(link) or reply.done():
                return
            if (status := profile.parse_version_6_alarm(bytes(data))) is not None:
                reply.set_result(status)

        async def unsubscribe() -> None:
            reply.cancel()
            with suppress(BleakError, TimeoutError, ConnectionError):
                async with asyncio.timeout(timeout), self._ble_lock:
                    if self._current(link):
                        await link.client.stop_notify(reader)

        async def wait_for_reply() -> profile.Version6AlarmStatus:
            async with asyncio.timeout(timeout):
                return await reply

        if cancel.is_set():
            note_frame_skipped()
            return
        try:
            async with asyncio.timeout(timeout), self._ble_lock:
                require_current()
                await link.client.start_notify(reader, receive)
            require_current()
            admit = partial(self._validate_alarm_route, link, reader)
            backend = native_bluez_backend(link.client)
            # Fail a busy diagnostic write. A retry could mix replies from
            # different attempts or outlast the advertisement qualification.
            write_operation = (
                partial(
                    write_bluez_with_admission, link.client, backend, link.writer,
                    response=True, admit=admit, on_submit=mark_submitted,
                    track_command_write=False, retry_in_progress=False,
                )
                if backend is not None else None
            )
            await self._write_gatt_with_retry(
                link.writer.uuid, ALARM_QUERY, cancel_event=cancel, response=True,
                characteristic=link.writer, expected_client=link.client,
                before_write=admit, track_command_write=True, settle_write=True,
                write_timeout=timeout, write_operation=write_operation,
                on_submit=mark_submitted if write_operation is None else None,
            )
            if cancel.is_set():
                return
            require_current()
            status = await cancellable(wait_for_reply(), cancel)
            require_current()
            self._alarm_status = status
        finally:
            await settled(unsubscribe())

    async def _write(
        self, link: _Link, word: int, cancel: asyncio.Event, *, track: bool,
        deadline: float | None = None, allow_expiry: bool = False,
        response: bool = False, on_submit: Callable[[], None] | None = None,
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

        def validate_confirmed_stop() -> None:
            validate()
            if not self._can_confirm_stop(link):
                raise BedNotConnectedError("bed_stop_unconfirmed")

        # Bound the whole attempt, including a stalled backend, within one
        # refresh period. Let an already submitted write settle before STOP.
        try:
            validate()
            write_operation = None
            if response:
                backend = native_bluez_backend(link.client)
                if backend is None:
                    raise BedNotConnectedError("bed_stop_unconfirmed")
                write_operation = partial(
                    write_bluez_with_admission, link.client, backend, link.writer,
                    response=True, admit=validate_confirmed_stop, on_submit=None,
                    track_command_write=False,
                )
            async with gatt_write_deadline(attempt_deadline):
                await self._write_gatt_with_retry(
                    link.writer.uuid, frame40(word), cancel_event=cancel, response=response,
                    characteristic=link.writer, expected_client=link.client, before_write=validate,
                    track_command_write=track,
                    settle_write=True, write_deadline=attempt_deadline,
                    on_submit=on_submit, write_operation=write_operation,
                )
            validate()
        except GattWriteDeadlineExpired:
            # The scheduler retires members when the shared hold ends.
            if not (capped and allow_expiry):
                raise

    def _note_unresolved_stop(self) -> None:
        _UNRESOLVED_STOP.add(self._coordinator)

    def _can_confirm_stop(self, link: _Link) -> bool:
        # ESPHome matches replies by address and handle, which cannot
        # distinguish a stale acknowledgment from this STOP write.
        return (
            native_bluez_backend(link.client) is not None
            and self._alarm_reader(link) is not None
            and self._advertises_version_6()
        )

    async def _release(self, link: _Link, *, track: bool = False) -> None:
        if self._current(link):
            self._note_unresolved_stop()
        loop = asyncio.get_running_loop()
        start = loop.time()
        cancel = asyncio.Event()
        wrote = False
        wrote_recovery_stop = False
        last_error: Exception | None = None

        for offset in profile.STOP_OFFSETS_S:
            await asyncio.sleep(max(0, start + offset - loop.time()))
            if not self._current(link):
                if track and not wrote:
                    raise BedNotConnectedError()
                break
            # Keep the immediate STOP delivery path. On the qualified alarm
            # route, the final attempt can also confirm receiver acceptance.
            response = offset == profile.STOP_OFFSETS_S[-1] and self._can_confirm_stop(link)
            try:
                await self._write(link, profile.STOP, cancel, track=track, response=response)
            except (BleakError, TimeoutError, ConnectionError) as err:
                last_error = err
            else:
                wrote = True
                wrote_recovery_stop |= response
        if not wrote and last_error is not None:
            raise last_error
        if wrote_recovery_stop and self._current(link):
            _UNRESOLVED_STOP.discard(self._coordinator)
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
                await self._write(
                    link, word, cancel, track=True, deadline=deadline,
                    on_submit=self._note_unresolved_stop,
                )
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
            allow_expiry=True, on_submit=self._note_unresolved_stop,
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
        preset_submitted = False

        def mark_preset_submitted() -> None:
            nonlocal preset_submitted
            preset_submitted = True

        async def write_at(offset: float, before: float, word: int) -> bool:
            await self._wait_until(start + offset, cancel)
            if cancel.is_set():
                note_frame_skipped()
                return False
            await self._write(
                link, word, cancel, track=word != profile.STOP, deadline=start + before,
                on_submit=mark_preset_submitted if word != profile.STOP else None,
            )
            return not cancel.is_set()

        async def stop_unfinished() -> None:
            if context is not None:
                context.active_action_key = None
            if not success:
                if preset_submitted:
                    self._note_unresolved_stop()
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
