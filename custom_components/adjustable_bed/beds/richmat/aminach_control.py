"""Aminach Control's single-actuator SJRN profile."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ...codec import richmat as codec
from ...command_scheduler import (
    current_command_context,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, bluetooth_errors_translated, invalid
from ...profiles import aminach_control as profile
from ...profiles.aminach_control import Action
from ...profiles.richmat_stop import StopKeys, stop_keys
from ..base import CONTROLLER_GESTURE_RELEASE, ProfileExecution
from ..cancellation import settled
from ..entity_specs import (
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    MotorControlSpec,
)
from ..richmat_app.receive import EXACT
from ..richmat_stop import RichmatStop, ends_position
from .transport import AppLink, select_app_link

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..base import ControllerSession

_PRESS_MS: Final = 1000
_WRITE_TIMEOUT_S: Final = 5.0
_UP, _DOWN = profile.MOVEMENT
_LOGGER = logging.getLogger(__name__)
LIGHT_AVAILABLE: Final = StateKey[bool | None]("aminach_control_light_available")


def select_gatt(client: BleakClient) -> AppLink:
    """Bind the writer and notification stream to one complete service."""
    try:
        link = select_app_link(client, profile.SJRN.transports, unique_service=True)
    except ValueError as err:
        raise BedNotConnectedError("aminach_control_gatt_route") from err
    if link.rx is None:
        raise BedNotConnectedError("aminach_control_gatt_route")
    return link


class AminachControlController(ProfileExecution[profile.AminachControlProfile], RichmatStop):
    """Own the startup and FIFO release for the selected receiver's live link."""

    profile = profile.SJRN

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: AppLink | None = None
        self._receiver = codec.NextHeaderBuffer()
        self._expiry: asyncio.TimerHandle | None = None
        self._capabilities_seen: set[str] = set()

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def auto_stops_on_idle(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    def on_gesture_release(self) -> bool:
        return True

    on_gesture_cancel = on_gesture_release

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.tx.uuid if self._link else codec.TRANSPORTS["w1"].write_uuid

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"capability_replies": sorted(self._capabilities_seen)}

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                LIGHT_AVAILABLE, LIGHT_AVAILABLE, LIGHT_AVAILABLE, "mdi:lightbulb-question"
            ),
        )

    def _is_current(self, link: AppLink) -> bool:
        return link is self._link and link.client is self.client and link.client.is_connected

    def _current_link(self) -> AppLink:
        if (link := self._link) is None or not self._is_current(link):
            raise BedNotConnectedError
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        if self._link is not None and self._is_current(self._link):
            return
        self.on_disconnect()
        link = select_gatt(client)
        rx = link.rx
        assert rx is not None
        self._link = link
        try:
            await client.start_notify(rx, partial(self._notification, link))
        except BaseException:
            self.on_disconnect()
            raise

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self._current_link()
        loop = asyncio.get_running_loop()
        start = loop.time()
        for delay_ms, label, action in profile.STARTUP:
            if delay_ms:
                await asyncio.sleep(max(0, start + delay_ms / 1000 - loop.time()))
            try:
                await self._send(link, action.encode(single=link.query_single), None)
            except (BleakError, OSError, TimeoutError) as err:
                if not self._is_current(link):
                    raise
                _LOGGER.debug("Aminach Control startup write %s failed: %s", label, err)

    def _notification(
        self, link: AppLink, sender: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        if not self._is_current(link):
            return
        self.forward_raw_notification(sender.uuid, bytes(data))
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        for frame in self._receiver.feed(bytes(data)):
            event = EXACT.get(frame.hex())
            if event == "light_available" and event not in self._capabilities_seen:
                self.forward_controller_state_update(LIGHT_AVAILABLE, True)
            if event in ("clock_available", "light_available"):
                self._capabilities_seen.add(event)
        if self._receiver.pending:
            self._expiry = asyncio.get_running_loop().call_later(
                self.profile.receive_expiry_s, self._receiver.expire
            )

    def on_disconnect(self) -> None:
        self._link = None
        self._receiver.expire()
        if "light_available" in self._capabilities_seen:
            self.forward_controller_state_update(LIGHT_AVAILABLE, None)
        self._capabilities_seen.clear()
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        if link is not None and link.rx is not None and link.client.is_connected:
            await link.client.stop_notify(link.rx)

    async def _send(
        self, link: AppLink, frame: bytes, event: asyncio.Event | None, *, queued: bool = False
    ) -> bool:
        async with self.ble_lock:
            if not self._is_current(link):
                if event is not None:
                    note_frame_skipped()
                raise BedNotConnectedError
            if event is not None and event.is_set():
                context = current_command_context()
                # A later STOP or replacement can supersede a release mid-drain.
                if not queued or (
                    context is not None and context.discard_queued_motion
                ):
                    note_frame_skipped()
                    return False
            response = "write-without-response" not in link.tx.properties
            self._record_command_trace(
                link.tx.uuid, frame, characteristic=link.tx, response=response
            )
            with bluetooth_errors_translated():
                async with asyncio.timeout(_WRITE_TIMEOUT_S):
                    self._frame_submitted(frame)
                    await link.client.write_gatt_char(link.tx, frame, response=response)
                    self._frame_written(frame)
            if event is None:
                note_write_not_counted()
            else:
                note_frame_written(event)
            return True

    async def _one_shot(self, action: Action) -> None:
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        await settled(self._send(link, action.encode(single=link.query_single), cancel))

    async def _hold(self, action: Action, duration_ms: int) -> None:
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        await settled(
            self._run_hold(link, action, self.leased_hold_ms(duration_ms), cancel),
            on_cancel=cancel.set,
        )

    async def _run_hold(
        self, link: AppLink, action: Action, duration_ms: int, cancel: asyncio.Event
    ) -> None:
        context = current_command_context()
        queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        movement = action.encode(single=link.query_single)
        loop = asyncio.get_running_loop()
        start = loop.time()
        tick_ms = self.profile.tick_ms

        async def wait_until(elapsed_ms: int) -> None:
            with suppress(TimeoutError):
                async with asyncio.timeout_at(start + elapsed_ms / 1000):
                    await cancel.wait()

        async def schedule_ticks() -> None:
            # Ticks stay independent of the characteristic write. The sentinel
            # queues release after the movement this gesture already admitted.
            try:
                for elapsed_ms in range(tick_ms, duration_ms + 1, tick_ms):
                    await wait_until(elapsed_ms)
                    if cancel.is_set() or not self._is_current(link):
                        return
                    queue.put_nowait(movement)
                if duration_ms % tick_ms:
                    await wait_until(duration_ms)
            finally:
                queue.put_nowait(None)

        producer = asyncio.create_task(schedule_ticks())
        fired = False
        write_error: Exception | None = None
        try:
            while (frame := await queue.get()) is not None:
                fired = True
                if not self._is_current(link):
                    note_frame_skipped()
                    break
                try:
                    if not await self._send(link, frame, cancel, queued=True):
                        break
                except (BleakError, OSError, TimeoutError) as err:
                    if write_error is None:
                        write_error = err
            if write_error is not None:
                raise write_error
        finally:
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
            if fired and self._is_current(link):
                await self._send(link, profile.STOP.encode(single=link.query_single), None)
                if context is not None:
                    context.cleanup_stop_sent = True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            MotorControlSpec(
                "head",
                "head",
                lambda controller: controller.move_head_up(),
                lambda controller: controller.move_head_down(),
                lambda controller: controller.stop_all(),
                hold=ControllerMotorHoldSpec(_UP, _DOWN, stop_scope="side", press_is_native=True),
            ),
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(profile.MOVEMENT)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in profile.MOVEMENT
            or type(duration_ms) is not int
            or not 1 <= duration_ms <= 60000
        ):
            raise invalid("aminach_control_hold")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._hold(profile.MOVEMENT[control], duration_ms)

    async def move_head_up(self) -> None:
        await self.hold_control(_UP, _PRESS_MS)

    async def move_head_down(self) -> None:
        await self.hold_control(_DOWN, _PRESS_MS)

    @property
    def stop_keys(self) -> StopKeys | None:
        codes = (action.code for action in (*profile.MOVEMENT.values(), profile.FLAT))
        return stop_keys(codes, sends_all_off=True)

    async def _write_stop_key(self, code: int) -> None:
        link = self._current_link()
        await self._send(link, codec.function(code, single=link.query_single), asyncio.Event())

    @ends_position
    async def stop_all(self) -> None:
        if CONTROLLER_GESTURE_RELEASE.get():
            return
        context = current_command_context()
        if context is not None and any(
            owner.cleanup_stop_sent for owner in context.preempted_contexts
        ):
            return
        link = self._current_link()
        await settled(
            self._send(
                link,
                profile.STOP.encode(single=link.query_single),
                self._coordinator.cancel_command,
            )
        )

    async def preset_flat(self) -> None:
        await self._one_shot(profile.FLAT)

    async def lights_toggle(self) -> None:
        await self._one_shot(profile.LAMP)

    async def move_legs_up(self) -> None:
        raise invalid("aminach_control_head_only")

    async def preset_memory(self, memory_num: int) -> None:
        raise invalid("aminach_control_no_memory")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all
    move_legs_down = move_feet_up = move_feet_down = move_legs_up
    program_memory = preset_memory
