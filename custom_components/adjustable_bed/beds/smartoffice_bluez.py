"""Observe explicit BlueZ Device1 fields before Bleak exposes the merged record."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.errors import AuthError, DBusError
from homeassistant.util.hass_dict import HassKey

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
_RETRY_SECONDS: Final = 1.0
_MAX_RETRY_SECONDS: Final = 60.0
_BLUEZ = "org.bluez"
_DEVICE = "org.bluez.Device1"
_OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
_PROPERTIES = "org.freedesktop.DBus.Properties"
_DBUS = "org.freedesktop.DBus"
_OWNER_RULE: Final = f"type='signal',sender='{_DBUS}',interface='{_DBUS}',member='NameOwnerChanged',arg0='{_BLUEZ}'"
_DEVICE_RULES: Final = (
    f"type='signal',sender='{_BLUEZ}',interface='{_OBJECT_MANAGER}'",
    f"type='signal',sender='{_BLUEZ}',interface='{_PROPERTIES}',member='PropertiesChanged',arg0='{_DEVICE}'",
)
_MONITOR: Final[HassKey[_DeviceMonitor]] = HassKey("adjustable_bed_smartoffice_bluez")


@dataclass(frozen=True, slots=True)
class DeviceFields:
    """A single adapter's explicit D-Bus signal, without cached fields."""

    adapter: str
    changed: dict[str, Variant]
    invalidated: list[str]
    removed: bool = False


type Receiver = Callable[[DeviceFields | None], None]


async def _add_match(bus: MessageBus, rule: str) -> bool:
    response = await bus.call(Message(
        destination=_DBUS, path="/org/freedesktop/DBus", interface=_DBUS,
        member="AddMatch", signature="s", body=[rule],
    ))
    return response is not None and response.message_type is MessageType.METHOD_RETURN


class _DeviceMonitor:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.receivers: dict[str, set[Receiver]] = {}
        self.task: asyncio.Task[None] | None = None
        self.owner: str | None = None
        self._owner_revision = 0

    def subscribe(self, address: str, receive: Receiver) -> Callable[[], None]:
        path_tail = "dev_" + address.replace(":", "_")
        receivers = self.receivers.setdefault(path_tail, set())
        receivers.add(receive)
        if self.task is None:
            self.task = self.hass.async_create_background_task(
                self.run(), "SmartOffice BlueZ Device1 signals", eager_start=False,
            )

        def release() -> None:
            receivers.discard(receive)
            if not receivers:
                self.receivers.pop(path_tail, None)
            if not self.receivers and self.task is not None:
                task, self.task = self.task, None
                self.owner = None
                task.cancel()

        return release

    def reset(self) -> None:
        for receivers in self.receivers.values():
            for receive in receivers.copy():
                receive(None)

    def message(self, message: Message) -> None:
        if message.message_type is not MessageType.SIGNAL:
            return
        if message.sender == _DBUS and message.interface == _DBUS and message.member == "NameOwnerChanged":
            if message.body[0] == _BLUEZ:
                self._owner_revision += 1
                self.owner = message.body[2] or None
                self.reset()
            return
        if self.owner is None or message.sender != self.owner:
            return

        removed = False
        invalidated: list[str] = []
        if message.interface == _OBJECT_MANAGER and message.member == "InterfacesAdded":
            path, interfaces = message.body
            if (changed := interfaces.get(_DEVICE)) is None:
                return
        elif message.interface == _OBJECT_MANAGER and message.member == "InterfacesRemoved":
            path, interfaces = message.body
            if _DEVICE not in interfaces:
                return
            changed, removed = {}, True
        elif message.interface == _PROPERTIES and message.member == "PropertiesChanged":
            interface, changed, invalidated = message.body
            if interface != _DEVICE:
                return
            path = message.path
        else:
            return
        if not path or not path.startswith("/org/bluez/"):
            return
        adapter, _, path_tail = path.removeprefix("/org/bluez/").partition("/")
        if not (receivers := self.receivers.get(path_tail)):
            return
        if "Adapter" in changed and changed["Adapter"].value != f"/org/bluez/{adapter}":
            return
        if "Address" in changed and changed["Address"].value.upper().replace(":", "_") != path_tail[4:]:
            return
        event = DeviceFields(adapter, changed, invalidated, removed)
        for receive in receivers.copy():
            receive(event)

    async def run(self) -> None:
        delay = _RETRY_SECONDS
        task = asyncio.current_task()
        try:
            while self.task is task and self.receivers:
                try:
                    await self._listen()
                except (AuthError, DBusError, OSError, EOFError):
                    _LOGGER.debug("SmartOffice BlueZ signal observation unavailable", exc_info=True)
                if self.task is not task:
                    return
                if self.owner is not None:
                    delay = _RETRY_SECONDS
                self.owner = None
                self.reset()
                await asyncio.sleep(delay)
                delay = min(delay * 2, _MAX_RETRY_SECONDS)
        finally:
            if self.task is task:
                self.task = None
                self.owner = None
                self.reset()

    async def _listen(self) -> None:
        bus = None
        listening = False
        task = asyncio.current_task()

        def receive(message: Message) -> None:
            if listening and self.task is task:
                self.message(message)

        try:
            async with asyncio.timeout(2):
                bus = MessageBus(bus_type=BusType.SYSTEM)
                await bus.connect()
                bus.add_message_handler(receive)
                listening = True
                # Know the sender before a Device1 match can deliver its first signal.
                if not await _add_match(bus, _OWNER_RULE):
                    return
                revision = self._owner_revision
                response = await bus.call(Message(
                    destination=_DBUS, path="/org/freedesktop/DBus", interface=_DBUS,
                    member="GetNameOwner", signature="s", body=[_BLUEZ],
                ))
                # A newer NameOwnerChanged may already have arrived with the reply.
                if (
                    self.task is task and self._owner_revision == revision
                    and response is not None and response.message_type is MessageType.METHOD_RETURN
                ):
                    self.owner = response.body[0]
                for rule in _DEVICE_RULES:
                    if not await _add_match(bus, rule):
                        return
            await bus.wait_for_disconnect()
        finally:
            if bus is not None:
                if listening:
                    listening = False
                    bus.remove_message_handler(receive)
                bus.disconnect()


def watch_device_fields(hass: HomeAssistant, address: str, receive: Receiver) -> Callable[[], None]:
    """Share one system bus connection while SmartOffice addresses are watched."""
    if (monitor := hass.data.get(_MONITOR)) is None:
        monitor = hass.data[_MONITOR] = _DeviceMonitor(hass)
    return monitor.subscribe(address, receive)
