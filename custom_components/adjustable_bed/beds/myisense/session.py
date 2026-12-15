"""The two myisense connections own their GATT roles and optional DIS reads."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...codec import keeson
from ...codec import myisense as wire
from ...command_scheduler import current_command_context
from ...const import KEESON_BASE_NOTIFY_SERVICE_UUID
from ...errors import BedNotConnectedError
from ...profiles.myisense import DIS
from ..base import BedController
from ..cancellation import cancellable

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..lifecycle import ControllerSession


BASE = keeson.TRANSPORTS["base"]
BASE_ROLES = (
    (BASE.service_uuid, BASE.write_uuid, "write"),
    (KEESON_BASE_NOTIFY_SERVICE_UUID, BASE.notify_uuid, "notify"),
)


def role(client: BleakClient, service: str, uuid: str, prop: str) -> BleakGATTCharacteristic:
    group = client.services.get_service(service)
    char = group.get_characteristic(uuid) if group else None
    if char is None or prop not in char.properties:
        raise BedNotConnectedError("myisense_roles")
    return char


def validate_roles(client: BleakClient, *, pump: bool) -> None:
    """Validate the selected product without reading or writing any value."""
    if pump:
        for uuid in (*wire.WRITE.values(), wire.PUMP_STOP):
            role(client, wire.PUMP_SERVICE, uuid, "write")
        for uuid in (*wire.READ.values(), wire.PUMP_STATUS):
            role(client, wire.PUMP_SERVICE, uuid, "read")
    else:
        for service, uuid, prop in BASE_ROLES:
            role(client, service, uuid, prop)


class Session(BedController):
    _link: BleakClient | None = None
    model: str = ""

    _opened_for: str | None = None
    _connected: float = 0

    def bind(self) -> None:
        self._link = self.client
        self._connected = asyncio.get_running_loop().time()
        command = current_command_context()
        self._opened_for = command.intent_id if command else None

    @property
    def pending_since(self) -> float | None:
        """Only the operation that opened this link can consume its pending delay."""
        command = current_command_context()
        if command is not None and self._opened_for == command.intent_id:
            return self._connected
        return None

    async def after_connect(self, seconds: float) -> None:
        opened = self.pending_since
        start = self._connected if opened is None else opened
        await self.pause(start + seconds - asyncio.get_running_loop().time())

    def live(self) -> BleakClient:
        link = self._link
        if (
            link is None
            or link is not self.client
            or not link.is_connected
            or self._coordinator.controller is not self
        ):
            raise BedNotConnectedError
        return link

    def role(self, service: str, uuid: str, prop: str) -> BleakGATTCharacteristic:
        return role(self.live(), service, uuid, prop)

    def on_disconnect(self) -> None:
        self._link = None
        self.model = ""

    async def async_after_connect(self, session: ControllerSession) -> None:
        client = self.live()
        info = client.services.get_service("0000180a-0000-1000-8000-00805f9b34fb")
        if info is None:
            return
        for uuid in DIS:
            char = info.get_characteristic(uuid)
            if char is None or "read" not in char.properties:
                continue
            try:
                value = await client.read_gatt_char(char)
            except BleakError, TimeoutError:
                continue
            if not session.is_current():
                break
            if uuid == DIS[0]:
                self.model = value.decode(errors="replace").strip("\0 ")
                session.store_device_info(None, self.model)

    async def pause(self, seconds: float) -> None:
        client = self.live()
        cancel = self._coordinator.cancel_command
        if seconds > 0:
            await cancellable(asyncio.sleep(seconds), cancel)
        if cancel.is_set() or self.live() is not client:
            raise asyncio.CancelledError
