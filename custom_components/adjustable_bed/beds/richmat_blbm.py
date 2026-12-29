"""The first-service Richmat session used by 智能床遥控器."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..card import memory_card
from ..codec import richmat as codec
from ..command_scheduler import (
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
)
from ..const import CONF_PRODUCT_TYPE
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..profiles import richmat_blbm as p
from .base import BedController, require_controller
from .cancellation import attempt_all, cancellable, settled
from .catalog_buttons import Kind, catalog_button, unique_buttons
from .entity_specs import ControllerButtonSpec, ControllerStateBinarySensorSpec, MotorControlSpec
from .richmat.fixed import FixedRichmatAppController, _Link
from .richmat_classic.transport import CORE_BLUETOOTH_HIDDEN_SERVICES

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from ..profiles.richmat import Button
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
ALARM_ENABLED: Final = StateKey[bool | None]("richmat_blbm_alarm_enabled")
_ALARM_REPLIES = {p.ALARM_ON: True, p.ALARM_OFF: False}


@dataclass(frozen=True, slots=True)
class _BlbmLink(_Link):
    notifications: tuple[BleakGATTCharacteristic, ...] = ()
    startup_writes: int = 0


def select_link(client: BleakClient, address: str) -> _BlbmLink:
    """Use the first app-visible service and its last write-with-response characteristic."""
    if not client.is_connected:
        raise BedNotConnectedError()
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError(p.RECEIVER_ERROR)
    service = min(
        (item for item in client.services if item.uuid.lower() not in CORE_BLUETOOTH_HIDDEN_SERVICES),
        key=lambda item: item.handle,
        default=None,
    )
    if service is None:
        raise BedNotConnectedError(p.RECEIVER_ERROR)
    chars = sorted(service.characteristics, key=lambda char: char.handle)
    writes = [char for char in chars if "write" in char.properties]
    if not writes:
        raise BedNotConnectedError(p.RECEIVER_ERROR)
    notifications = tuple(char for char in chars if {"notify", "indicate"}.intersection(char.properties))
    return _BlbmLink(
        client, writes[-1], None, False, write_with_response=True,
        notifications=notifications, startup_writes=len(writes),
    )


class BlbmController(FixedRichmatAppController):
    """Run the selected two- or three-memory layout on its own BLE link."""

    _immediate_first_pulse = True

    def __init__(self, coordinator: AdjustableBedCoordinator, layout: p.Layout) -> None:
        super().__init__(coordinator, layout.profile, (), gatt_error_key=p.RECEIVER_ERROR)
        self._long_press_presets = layout.long_press_presets
        self._subscriptions: dict[int, object] = {}

    @property
    def stop_keys(self) -> None:
        # The app's only release is 6E; its effect on a recalled position is unknown.
        return None

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        return False

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return isinstance(self._link, _BlbmLink) and bool(self._link.notifications)

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        self._link = link = select_link(client, session.address)
        self._subscriptions.clear()
        await session.async_start_notify()
        await asyncio.sleep(p.STARTUP_MS / 1000)

        def check_session() -> None:
            if not session.is_current():
                raise BedNotConnectedError

        # Each writable characteristic queues a startup on the final writer.
        for _ in range(link.startup_writes):
            await self._write_on(
                link, p.STARTUP, asyncio.Event(),
                before_write=check_session, track_command_write=False,
            )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._current_link()
        assert isinstance(link, _BlbmLink)

        def receive(token: object, sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._link is link and self.client is link.client and link.client.is_connected
                and self._subscriptions.get(sender.handle) is token
            ):
                payload = bytes(data)
                self.forward_raw_notification(sender.uuid, payload)
                if payload in _ALARM_REPLIES:
                    self.forward_controller_state_update(ALARM_ENABLED, _ALARM_REPLIES[payload])

        async with self.ble_lock:
            for char in link.notifications:
                self._current_link(link)
                if char.handle in self._subscriptions:
                    continue
                token = self._subscriptions[char.handle] = object()
                try:
                    started = await link.client.start_notify(char, partial(receive, token))
                except BleakError as err:
                    # A notification failure does not stop the app selecting its writer.
                    _LOGGER.debug("Could not subscribe to Richmat alarm feedback: %s", type(err).__name__)
                    started = False
                if started is False and self._subscriptions.get(char.handle) is token:
                    del self._subscriptions[char.handle]

    async def stop_notify(self) -> None:
        link = self._link
        if not isinstance(link, _BlbmLink):
            return
        async with self.ble_lock:
            if self._link is not link or self.client is not link.client:
                return
            active = tuple(char for char in link.notifications if char.handle in self._subscriptions)
            self._subscriptions.clear()

            async def unsubscribe(char: BleakGATTCharacteristic) -> None:
                self._current_link(link)
                await link.client.stop_notify(char)

            if link.client.is_connected:
                await attempt_all(partial(unsubscribe, char) for char in active)

    def _reset_notification_state(self) -> None:
        self._subscriptions.clear()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, timed_move_fn=partial(self._timed_move, axis=axis), stop_scope="side")
            for spec, axis in zip(super().motor_control_specs[:2], (
                ("head_up", "head_down"), ("feet_up", "feet_down"),
            ), strict=True)
        )

    @staticmethod
    async def _timed_move(
        controller: BedController, up: bool, duration_ms: int, *, axis: tuple[Button, Button],
    ) -> None:
        target = require_controller(controller, BlbmController)
        await target._move_with_stop(target._code(axis[0 if up else 1]), duration_ms=duration_ms)

    async def _recall(self, code: int) -> None:
        await self._gesture(code)

    async def _gesture(self, code: int, *, long_press: bool = False) -> None:
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        loop = asyncio.get_running_loop()
        release_at: float | None = None

        def pressed() -> None:
            nonlocal release_at
            release_at = loop.time() + p.TICK_MS / 1000

        async def release() -> None:
            if release_at is not None:
                await asyncio.sleep(max(0, release_at - loop.time()))
                await self._release_hold(link, context)

        async with self.releasing(release):
            if long_press:
                try:
                    await cancellable(asyncio.sleep(p.LONG_PRESS_MS / 1000), cancel)
                except asyncio.CancelledError:
                    note_frame_skipped()
                    raise
            await self._write_on(link, self.profile.frame(code), cancel, before_write=pressed)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"memory {memory_num}")
        await self._gesture(self.profile.memory[memory_num - 1][1], long_press=True)

    @staticmethod
    async def _long_press(controller: BedController, *, key: str) -> None:
        target = require_controller(controller, BlbmController)
        for name, _, code in target._long_press_presets:
            if name == key:
                await target._gesture(code, long_press=True)
                return
        raise target.not_supported(key)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        memory = (
            ControllerButtonSpec(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda controller, slot=slot: controller.program_memory_confirmed(slot),
                translation_key=f"program_memory_{slot}",
                requires_confirmation=True,
                enforce_confirmation=True,
                icon="mdi:content-save",
                card=memory_card(slot, save=True),
            )
            for slot in range(1, self.memory_slot_count + 1)
        )
        presets = (
            catalog_button(
                f"richmat_blbm_long_{key}", label, partial(self._long_press, key=key),
                kind=Kind.PRESET, enforce_confirmation=True,
            )
            for key, label, _ in self._long_press_presets
        )
        return unique_buttons((*memory, *presets))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability()

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                ALARM_ENABLED, ALARM_ENABLED, ALARM_ENABLED, "mdi:alarm",
                entity_registry_enabled_default=True, entity_category=None,
            ),
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        caller = asyncio.current_task()
        loop = asyncio.get_running_loop()
        second_at: float | None = None

        def first_sent() -> None:
            nonlocal second_at
            if caller is not None and caller.cancelling():
                note_frame_skipped()
                raise asyncio.CancelledError
            second_at = loop.time() + p.ALARM_SPACING_MS / 1000

        if alarm.enabled:
            now = int(dt_util.now().timestamp())
            delta = int(alarm.occurrence().timestamp()) - now
            minutes = (delta + (86400 if delta < 60 else 0)) // 60
            if not 1 <= minutes <= 65535:
                raise invalid("alarm_time_passed", device_name=self._coordinator.name)
            low, high = codec.countdown(minutes, p.ALARM_QUALIFIER)
        else:
            low, high = codec.countdown(0, 0)

        async def send_pair() -> None:
            await self._write_on(link, low, cancel, before_write=first_sent)
            if second_at is not None:
                await asyncio.sleep(max(0, second_at - loop.time()))
                # Finish an admitted pair, on its original link, even if STOP just arrived.
                with command_frames_counted():
                    await self._write_on(link, high, asyncio.Event())

        await settled(send_pair(), eager_start=True)


def build_controller(ctx: BuildContext) -> BlbmController:
    """The saved picker choice owns the layout, independently of the receiver's name."""
    layout = ctx.data.get(CONF_PRODUCT_TYPE)
    if not isinstance(layout, str) or layout not in p.LAYOUTS:
        raise invalid("richmat_classic_layout")
    return BlbmController(ctx.coordinator, p.LAYOUTS[layout])
