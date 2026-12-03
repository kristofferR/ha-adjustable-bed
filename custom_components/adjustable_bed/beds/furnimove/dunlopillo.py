"""Dunlopillo offline movement and receiver status on the ordinary carrier."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...card import CARD_HIDDEN
from ...errors import BedNotConnectedError, invalid
from ...profiles import dunlopillo_offline as app
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController
from ..entity_specs import ControllerStateBinarySensorSpec, ControllerStateSensorSpec
from .controller import FurniMoveController, _state_key

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
_MODEL = "furnimove_model"
_LIGHT = "furnimove_ubl"
_SYNC = "furnimove_sync"
_LOCK = "furnimove_child_lock"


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

    def _clear_session(self) -> None:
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
        if self._notifying:
            await self.stop_notify()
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
        if feedback is not None and "notify" in feedback.properties:
            subscribed = False

            def on_feedback(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if (
                    subscribed
                    and sender is self._feedback_characteristic
                    and self._motion_link_current(link)
                ):
                    self._handle_notification(sender, data)

            try:
                async with self._ble_lock:
                    require_current_link()
                    await client.start_notify(feedback, on_feedback)
                    require_current_link()
                    subscribed = True
                self._notifying.append(feedback)
            except (BleakError, TimeoutError):
                require_current_link()
                _LOGGER.debug("Dunlopillo feedback subscription unavailable", exc_info=True)

        async def read_optional(characteristic: BleakGATTCharacteristic, offset: float) -> bytes | None:
            await asyncio.sleep(max(0, started + offset - loop.time()))
            try:
                async with self._ble_lock:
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
