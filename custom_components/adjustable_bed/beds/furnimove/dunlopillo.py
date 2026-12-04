"""Dunlopillo offline movement and receiver status on the ordinary carrier."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ...bluetooth_transport import esphome_backend
from ...card import CARD_HIDDEN
from ...command_scheduler import capture_caller_cancellation
from ...errors import BedNotConnectedError, invalid
from ...profiles import dunlopillo_offline as app
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController
from ..cancellation import settled
from ..entity_specs import ControllerStateBinarySensorSpec, ControllerStateSensorSpec
from .controller import FurniMoveController, _MotionLink, _state_key

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak_esphome.backend.client import ESPHomeClient

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
_MODEL = "furnimove_model"
_LIGHT = "furnimove_ubl"
_SYNC = "furnimove_sync"
_LOCK = "furnimove_child_lock"
_OPTIONAL_GATT_TIMEOUT: Final = 2.0  # Home Assistant startup bound.


@dataclass(slots=True)
class _FeedbackSubscription:
    link: _MotionLink
    characteristic: BleakGATTCharacteristic
    retired: bool = False
    stop_proxy: Callable[[], None] | None = None


async def _start_proxy_feedback(
    proxy: ESPHomeClient,
    feedback: BleakGATTCharacteristic,
    callback: Callable[[BleakGATTCharacteristic, bytearray], None],
    is_current: Callable[[], bool],
) -> Callable[[], None]:
    """Settle API registration before considering a v3 descriptor write."""
    from aioesphomeapi import BluetoothConnectionDroppedError, BluetoothProxyFeature
    from aioesphomeapi.core import APIConnectionError
    from bleak_esphome.backend.client import CCCD_NOTIFY_BYTES, CCCD_UUID, api_error_as_bleak_error

    @api_error_as_bleak_error
    async def subscribe(proxy: ESPHomeClient) -> Callable[[], None]:
        api, address, handle = proxy._client, proxy._address_as_int, feedback.handle
        connection = api._connection
        key = (address, handle)
        if handle in proxy._notify_cancels:
            raise BleakError("Dunlopillo feedback is already subscribed")
        cccd = None
        if proxy._feature_flags & BluetoothProxyFeature.REMOTE_CACHING.value:
            cccd = feedback.get_descriptor(CCCD_UUID)
            if cccd is None:
                raise BleakError("Dunlopillo feedback has no client configuration descriptor")

        registration = None
        remove_matcher = None
        started = False
        cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _OPTIONAL_GATT_TIMEOUT

        def current_route() -> bool:
            return (
                is_current() and proxy.is_connected
                and proxy._client is api and api._connection is connection
            )

        async def register() -> None:
            nonlocal registration, remove_matcher, started
            if cancelling():
                raise asyncio.CancelledError
            if not current_route():
                raise BedNotConnectedError
            started = True
            # aioesphomeapi removes its handler on its own timeout, but
            # CancelledError bypasses that cleanup while waiting for the ACK.
            registration = await api.bluetooth_gatt_start_notify(
                address, handle, lambda _, data: callback(feedback, data), _OPTIONAL_GATT_TIMEOUT,
            )
            remove_matcher = api._notify_callbacks[key]

        def stop(*, remote: bool = True) -> None:
            owner = api._notify_callbacks.get(key)
            if registration is not None:
                if proxy._notify_cancels.get(handle) is registration:
                    del proxy._notify_cancels[handle]
                if owner is remove_matcher:
                    registration[1]()
                elif remove_matcher is not None:
                    # A new route can reuse the API key. Detach only our matcher.
                    remove_matcher()
            if remote and started and owner is remove_matcher and current_route():
                with suppress(APIConnectionError):
                    api.bluetooth_gatt_stop_notify(address, handle)

        try:
            await settled(register())
            if not current_route():
                raise BedNotConnectedError
            if cccd is not None:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise TimeoutError
                await api.bluetooth_gatt_write_descriptor(
                    address, cccd.handle, CCCD_NOTIFY_BYTES, remaining,
                )
            if not current_route():
                raise BedNotConnectedError
            assert registration is not None
            proxy._notify_cancels[handle] = registration
        except BaseException as err:
            stop(remote=not isinstance(err, BluetoothConnectionDroppedError))
            if not isinstance(err, asyncio.CancelledError) and cancelling():
                raise asyncio.CancelledError from None
            raise
        return stop

    return await subscribe(proxy)


def require_peer(client: BleakClient, address: str) -> None:
    """Check the actual connected peer before operating on its GATT table."""
    if not client.is_connected:
        raise BedNotConnectedError
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("dunlopillo_offline_peer")


def select_roles(client: BleakClient, address: str) -> dict[str, BleakGATTCharacteristic]:
    """Require the ordinary writer and retain the last object for each role."""
    require_peer(client, address)
    roles = {
        characteristic.uuid.lower(): characteristic
        for service in client.services or ()
        for characteristic in service.characteristics
        if characteristic.uuid.lower() in {app.WRITE, app.FEEDBACK, app.MODEL, app.NAME}
    }
    writer = roles.get(app.WRITE)
    if writer is None or not {"write", "write-without-response"}.intersection(writer.properties):
        raise BedNotConnectedError("dunlopillo_offline_gatt")
    return roles


def validate_dunlopillo_name(name: str) -> None:
    """Validate the receiver rename field used by the app's edit screen."""
    if len(name) > 25 or not re.fullmatch(
        r"[a-zA-Z0-9ÆØÅæøå]*[a-zA-ZÆØÅæøå][a-zA-Z0-9ÆØÅæøå]*", name.strip(" \t\n\r\f\v")
    ):
        raise invalid("dunlopillo_invalid_name")


class DunlopilloOfflineController(FurniMoveController):
    """Use the signed APK's local handset with the receiver selected in setup."""

    _bind_all_holds = True
    read_positions = BedController.read_positions
    supports_massage_toggle_control = FurniMoveController.supports_massage
    supports_massage_intensity_step_control = FurniMoveController.supports_massage
    supports_head_massage_toggle_control = FurniMoveController.supports_massage
    supports_head_massage_intensity_step_control = FurniMoveController.supports_massage
    supports_foot_massage_toggle_control = FurniMoveController.supports_massage
    supports_foot_massage_intensity_step_control = FurniMoveController.supports_massage

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, handset_id=app.OFFLINE)
        self._state.update(dict.fromkeys((_MODEL, _LIGHT, _SYNC, _LOCK)))
        self._feedback_subscription: _FeedbackSubscription | None = None
        self._notify_lock = asyncio.Lock()

    def _clear_session(self) -> None:
        if self._feedback_subscription is not None:
            self._feedback_subscription.retired = True
        self._write_characteristic = self._feedback_characteristic = self._gap_name = None
        self._info.clear()
        for key in (_MODEL, _SYNC, _LOCK):
            self._publish(key, None)
        self._state[_LIGHT] = None
        self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

    async def async_discover_capabilities(self) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        self._clear_session()
        roles = select_roles(client, self._coordinator.address)
        self._write_characteristic = roles[app.WRITE]
        self._feedback_characteristic = roles.get(app.FEEDBACK)
        self._gap_name = roles.get(app.NAME)
        if model := roles.get(app.MODEL):
            self._info["model"] = model

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self._notify_lock:
            if self._feedback_subscription is not None:
                await self._stop_notify()
            try:
                await self._start_notify(callback)
            except BaseException:
                if self._feedback_subscription is not None:
                    await self._stop_notify()
                raise

    async def stop_notify(self) -> None:
        async with self._notify_lock:
            await self._stop_notify()

    async def _stop_notify(self) -> None:
        subscription = self._feedback_subscription
        try:
            if subscription is not None:
                subscription.retired = True
                # A restart must wait for teardown even if the caller cancels.
                await settled(self._stop_feedback(subscription))
        finally:
            self._feedback_subscription = None
            self._clear_session()

    async def _stop_feedback(self, subscription: _FeedbackSubscription) -> None:
        async with self._ble_lock:
            if subscription.stop_proxy is not None:
                subscription.stop_proxy()
            else:
                await self._stop_direct_feedback(subscription)

    async def _stop_direct_feedback(self, subscription: _FeedbackSubscription) -> None:
        if self._motion_link_current(subscription.link):
            with suppress(BleakError, TimeoutError):
                async with asyncio.timeout(_OPTIONAL_GATT_TIMEOUT):
                    await subscription.link.client.stop_notify(subscription.characteristic)

    async def _start_notify(self, callback: Callable[[str, float], None] | None) -> None:
        if self._write_characteristic is None:
            await self.async_discover_capabilities()
        self._notify_callback = callback
        link = self._motion_link()
        client = link.client

        def require_current_link() -> None:
            if not self._motion_link_current(link):
                raise BedNotConnectedError

        loop = asyncio.get_running_loop()
        started = loop.time()
        feedback = self._feedback_characteristic
        pending_feedback: list[bytearray] | None = None
        subscription = _FeedbackSubscription(link, feedback) if feedback is not None else None

        def on_feedback(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                subscription is None
                or subscription.retired
                or self._feedback_subscription is not subscription
                or sender is not self._feedback_characteristic
                or sender is not subscription.characteristic
                or not self._motion_link_current(link)
            ):
                return
            if pending_feedback is not None:
                pending_feedback.append(data.copy())
            else:
                self._handle_notification(sender, data)

        if subscription is not None and "notify" in subscription.characteristic.properties:
            # The receiver can report state before we know which layout it uses.
            pending_feedback = []
            async with self._ble_lock:
                require_current_link()
                proxy = esphome_backend(client)
                self._feedback_subscription = subscription
                try:
                    if proxy is None:
                        async with asyncio.timeout(_OPTIONAL_GATT_TIMEOUT):
                            await client.start_notify(subscription.characteristic, on_feedback)
                    else:
                        subscription.stop_proxy = await _start_proxy_feedback(
                            proxy, subscription.characteristic, on_feedback,
                            lambda: (
                                self._motion_link_current(link)
                                and self._feedback_subscription is subscription
                                and esphome_backend(client) is proxy
                            ),
                        )
                    require_current_link()
                except BaseException as err:
                    subscription.retired = True
                    pending_feedback = None
                    try:
                        if subscription.stop_proxy is not None:
                            subscription.stop_proxy()
                        elif proxy is None:
                            await settled(self._stop_direct_feedback(subscription))
                    finally:
                        self._feedback_subscription = None
                    if not isinstance(err, (BleakError, TimeoutError)):
                        raise
                    require_current_link()
                    _LOGGER.debug("Dunlopillo feedback subscription unavailable", exc_info=True)

        async def read_optional(characteristic: BleakGATTCharacteristic, offset: float) -> bytes | None:
            await asyncio.sleep(max(0, started + offset - loop.time()))
            try:
                async with asyncio.timeout(_OPTIONAL_GATT_TIMEOUT), self._ble_lock:
                    require_current_link()
                    data = await client.read_gatt_char(characteristic)
                    require_current_link()
                    return bytes(data)
            except (BleakError, TimeoutError):
                require_current_link()
                _LOGGER.debug("Dunlopillo read unavailable for %s", characteristic.uuid, exc_info=True)
                return None

        model = self._info.get("model")
        if model is not None and "read" in model.properties:
            data = await read_optional(model, app.MODEL_READ_SECONDS)
            if data is not None:
                self._publish(_MODEL, data.decode("utf-8", errors="replace"))
        if feedback is not None and pending_feedback is not None:
            require_current_link()
            reports, pending_feedback = pending_feedback, None
            for report in reports:
                on_feedback(feedback, report)
        if feedback is not None and "read" in feedback.properties:
            data = await read_optional(feedback, app.FEEDBACK_READ_SECONDS)
            if data is not None:
                self._parse_feedback(data)

    def _parse_feedback(self, data: bytes) -> None:
        if len(data) < 10 or data[0] != 0x09:
            return
        light, flags = (4, 5) if self._state[_MODEL] == "CU170" else (3, 2)
        self._publish(_LIGHT, bool(data[light] & data[light + 4] & 0x02))
        if data[flags + 4] != 0x04:
            self._publish(_SYNC, bool(data[flags] & data[flags + 4] & 0x10))
        self._publish(_LOCK, bool(data[flags] & data[flags + 4] & 0x04))

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "handset_id": self.profile.handset_id,
            "profile_source": self.profile.source,
            **{key: self._state[key] for key in (_MODEL, _LIGHT, _SYNC, _LOCK)},
        }

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            *super().controller_state_binary_sensor_specs,
            ControllerStateBinarySensorSpec(
                "dunlopillo_under_bed_light",
                "dunlopillo_under_bed_light",
                UNDER_BED_LIGHTS_ON,
                "mdi:lightbulb",
                entity_registry_enabled_default=True,
                card=CARD_HIDDEN,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(_MODEL, _MODEL, _state_key(_MODEL), "mdi:information-outline"),
        )

    def _validate_hold_write(self) -> None:
        if self._state[_LOCK] is True:
            raise invalid("dunlopillo_child_lock_active")

    async def _release(
        self, consumer: str = "main", *, dot: bool = True, query: bool = False
    ) -> None:
        """Release ends refresh. The offline handset defines no release frame."""

    def validate_furnimove_action(
        self, row_index: int, *, duration_ms: int | None = None, consumer: str = "app"
    ) -> tuple[str, str]:
        if consumer == "widget":
            raise ValueError("The offline handset has no widget actions")
        return super().validate_furnimove_action(row_index, duration_ms=duration_ms, consumer=consumer)

    @property
    def supports_device_rename(self) -> bool:
        characteristic = self._gap_name
        return characteristic is not None and bool(
            {"write", "write-without-response"}.intersection(characteristic.properties)
        )

    def validate_furnimove_rename(self, name: str) -> None:
        validate_dunlopillo_name(name)
