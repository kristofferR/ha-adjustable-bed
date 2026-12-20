"""One-shot vibrasonic audio and massage keys with optional version feedback."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.components import bluetooth

from ..bluetooth_freshness import has_fresh_advertisement_timestamp
from ..codec import vibra_sonic as codec
from ..command_scheduler import (
    CommandOutcome,
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
)
from ..controller_state import StateKey
from ..errors import BedNotConnectedError
from ..execution import HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import vibrasonic as app
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .catalog_buttons import Kind, catalog_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_VERSION: Final = StateKey[str | None]("vibrasonic_firmware_version")


class _Skipped(Exception):
    """The caller cancelled or the lease expired before submission."""


@dataclass(frozen=True, slots=True)
class _Receiver:
    client: BleakClient
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic | None


def select_receiver(hass: HomeAssistant, client: BleakClient, address: str) -> _Receiver:
    """Check the same advertisement and GATT roles in setup and on each link."""
    info = bluetooth.async_last_service_info(hass, address, connectable=True)
    if not (
        client.is_connected and info is not None
        and address.upper() == client.address.upper() == info.address.upper() == info.device.address.upper()
        and has_fresh_advertisement_timestamp(info) and app.matches(info)
    ):
        raise BedNotConnectedError("vibrasonic_receiver")
    services = [s for s in client.services if s.uuid.lower() == codec.SERVICE]
    if len(services) != 1:
        raise BedNotConnectedError("vibrasonic_receiver")

    def role(uuid: str, *properties: str) -> BleakGATTCharacteristic | None:
        matches = [c for c in services[0].characteristics if c.uuid.lower() == uuid]
        if len(matches) == 1 and set(properties).intersection(matches[0].properties):
            char = matches[0]
            if client.services.get_characteristic(char.handle) is char:
                return char
        return None

    writer = role(codec.WRITE, "write-without-response")
    if writer is None:
        raise BedNotConnectedError("vibrasonic_receiver")
    return _Receiver(client, writer, role(codec.NOTIFY, "notify", "indicate"))


class VibrasonicController(BedController):
    """The version channel is independent of every control key."""

    _receiver: _Receiver | None = None
    _session: ControllerSession | None = None
    _subscription: object | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def _current(self, receiver: _Receiver) -> bool:
        return (
            self._receiver is receiver and self.client is receiver.client
            and self._session is not None and self._session.is_current()
        )

    def _live(self, expected: _Receiver | None = None) -> _Receiver:
        receiver = expected or self._receiver
        if receiver is None or not self._current(receiver):
            raise BedNotConnectedError()
        return receiver

    async def async_on_connect(self, session: ControllerSession) -> None:
        if session.client is None or not session.is_current():
            raise BedNotConnectedError()
        receiver = select_receiver(session.hass, session.client, self._coordinator.address)
        self._receiver, self._session = receiver, session
        self.forward_controller_state_updates(_VERSION(None))
        try:
            await session.async_start_notify()
        except (BleakError, OSError):
            _LOGGER.debug("Could not subscribe to vibrasonic version reports", exc_info=True)
        try:
            await self._send(receiver, codec.VERSION_QUERY, startup=True)
        except (BleakError, OSError):
            _LOGGER.debug("Could not query vibrasonic firmware", exc_info=True)
        self._live(receiver)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self._ble_lock:
            receiver = self._live()
            notifier = receiver.notifier
            if notifier is None or self._subscription is not None:
                return
            token = self._subscription = object()

            def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self._subscription is not token or not self._current(receiver):
                    return
                raw = bytes(data)
                self.forward_raw_notification(notifier.uuid, raw)
                if (version := codec.firmware_version(raw)) is not None:
                    self.forward_controller_state_updates(_VERSION(version))

            try:
                async with asyncio.timeout(app.OPERATION_TIMEOUT_S):
                    await receiver.client.start_notify(notifier, receive)
            except BaseException:
                if self._subscription is token:
                    self._subscription = None
                raise

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            receiver = self._receiver
            token, self._subscription = self._subscription, None
            if token is not None and receiver is not None and receiver.notifier and self._current(receiver):
                await receiver.client.stop_notify(receiver.notifier)

    def on_disconnect(self) -> None:
        self._receiver = self._session = self._subscription = None

    async def _send(
        self, receiver: _Receiver, frame: bytes, cancel: asyncio.Event | None = None,
        *, startup: bool = False,
    ) -> None:
        backend = native_bluez_backend(receiver.client)

        def validate() -> None:
            self._live(receiver)
            context = current_command_context()
            if context is None or startup:
                return
            if context.caller_is_cancelling is not None and context.caller_is_cancelling():
                raise _Skipped
            if (
                context.hold_deadline is not None
                and context.cancel_reason is not CommandOutcome.RELEASED
                and asyncio.get_running_loop().time() >= context.hold_deadline
            ):
                raise _Skipped

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                receiver.client, backend, receiver.writer, outbound, response=False,
                admit=validate, on_submit=None, retry_in_progress=False, track_command_write=not startup,
            )

        try:
            await self._write_gatt_with_retry(
                codec.WRITE, frame, characteristic=receiver.writer, expected_client=receiver.client,
                response=False, cancel_event=cancel, before_write=validate,
                write_operation=bluez_write if backend is not None else None,
                track_command_write=not startup, settle_write=True, write_timeout=app.OPERATION_TIMEOUT_S,
            )
        except _Skipped:
            note_frame_skipped()

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(self._live(), command, cancel_event)

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.LONG_ACTIONS)

    @property
    def releases_hold_after_prepare(self) -> bool:
        return True

    def on_gesture_release(self) -> bool:
        return True

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.LONG_ACTIONS or not 0 < duration_ms <= HOLD_CEILING_MS:
            raise self.not_supported("this held control")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Release while pending sends the short key. STOP and expiry send nothing."""
        self.validate_hold_control(control, duration_ms)
        receiver = self._live()
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started = loop.time()
        if context is not None and context.hold_preparation_started_at is not None:
            started = context.hold_preparation_started_at
        threshold = app.POWER_MS if control == "power_off" else app.LONG_MS
        if not cancel.is_set():
            try:
                async with asyncio.timeout_at(started + min(duration_ms, threshold) / 1000):
                    await cancel.wait()
            except TimeoutError:
                pass
        if cancel.is_set():
            if (
                context is None or context.cancel_reason is not CommandOutcome.RELEASED
                or context.cancellation_started_at is None
                or context.cancellation_started_at >= started + threshold / 1000
            ):
                note_frame_skipped()
                return
            cancel = context.cancel_event_after(context.cancel_generation)
        elif duration_ms >= threshold:
            action = app.LONG_ACTIONS[control]
            if action is None:
                return
            control = action
        with command_frames_counted():
            await self._send(receiver, codec.command(app.KEYS[control].word), cancel)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = []
        for control, key in app.KEYS.items():
            async def press(controller: BedController, word: int = key.word) -> None:
                await require_controller(controller, VibrasonicController).write_command(codec.command(word))

            button = catalog_button(
                f"vibrasonic_{control}", key.label, press,
                kind=Kind.MASSAGE if key.massage else Kind.AUDIO,
                hold=ControllerHoldSpec(control) if control in app.LONG_ACTIONS else None,
            )
            if button is not None:
                buttons.append(button)

        async def refresh(controller: BedController) -> None:
            target = require_controller(controller, VibrasonicController)
            await target.start_notify()
            await target.write_command(codec.VERSION_QUERY)

        query = catalog_button(
            "vibrasonic_query_version", "Refresh firmware version", refresh,
            kind=Kind.EXTRA, diagnostic=True, inspection=True,
        )
        assert query is not None
        return (*buttons, query)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (ControllerStateSensorSpec(
            "vibrasonic_firmware_version", "vibrasonic_firmware_version", _VERSION, "mdi:chip",
        ),)

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    async def stop_all(self) -> None:
        """Cancellation ends a pending key. There is no STOP packet."""

    async def _unavailable(self, memory_num: int = 0) -> None:
        raise self.not_supported("base movement or memory")

    move_back_up = move_back_down = move_back_stop = _unavailable
    move_legs_up = move_legs_down = move_legs_stop = _unavailable
    move_head_up = move_head_down = move_head_stop = _unavailable
    move_feet_up = move_feet_down = move_feet_stop = _unavailable
    preset_flat = preset_memory = program_memory = _unavailable
