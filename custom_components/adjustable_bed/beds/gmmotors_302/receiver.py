"""Service order and characteristic properties select the wire format on each link."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ...alarm import AlarmCapability
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles import gmmotors_302 as app
from ..base import BedController
from ..entity_specs import ControllerStateBinarySensorSpec

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...alarm import AlarmRequest
    from ..base import ControllerSession

_TEXT_RECEIVER: Final = StateKey[bool]("gmmotors_302_text_receiver")
_ALARM: Final = StateKey[bool | None]("gmmotors_302_alarm")


class _ExpiredPoll(Exception):
    """The BLE lane became available after a timed gesture ended."""


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    receive: BleakGATTCharacteristic
    raw: bool


class Receiver(BedController):
    """One selected peripheral. A command and its cleanup share the original Link."""

    _link: Link | None = None
    _subscription: object | None = None
    _status: int | None = None
    raw: bool | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.write.uuid if self._link else ""

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return self.raw is not None

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return self._link is not None and "notify" in self._link.receive.properties

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"status": self._status, "text_transport": self.raw}

    async def async_discover_capabilities(self) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        services = list(client.services)
        if len(services) < 3:
            raise failed("gmmotors_302_gatt")
        service = client.services.get_service(services[2].uuid)
        if service is None or len(service.characteristics) < 2:
            raise failed("gmmotors_302_gatt")
        first, second = service.characteristics[:2]
        raw = "write" in second.properties
        write, receive = (second, first) if raw else (first, second)
        if not {"write", "write-without-response"}.intersection(write.properties):
            raise failed("gmmotors_302_gatt")
        self._link = Link(client, write, receive, raw)
        self.raw = raw

    def live(self, owner: Link | None = None) -> Link:
        link = self._link
        if (
            link is None
            or owner is not None
            and link is not owner
            or self.client is not link.client
            or not link.client.is_connected
        ):
            raise BedNotConnectedError
        return link

    async def send(
        self,
        link: Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        track: bool = True,
        deadline: float | None = None,
    ) -> None:
        def check() -> None:
            self.live(link)
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                note_frame_skipped()
                raise _ExpiredPoll

        try:
            await self._write_gatt_with_retry(
                link.write.uuid,
                frame,
                cancel_event=cancel,
                characteristic=link.write,
                response="write" in link.write.properties,
                expected_client=link.client,
                before_write=check,
                track_command_write=track,
                settle_write=True,
                write_timeout=5,
            )
        except _ExpiredPoll:
            return

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self.live()
        if not self.requires_notification_channel or self._subscription is not None:
            return
        token = self._subscription = object()

        def received(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._subscription is not token
                or link is not self._link
                or self.client is not link.client
                or not link.client.is_connected
                or sender.handle != link.receive.handle
                or sender.uuid != link.receive.uuid
            ):
                return
            value = bytes(data)
            self.forward_raw_notification(sender.uuid, value)
            if value == app.STATUS:
                self._status = 5
            elif value in app.ALARM:
                self.forward_controller_state_updates(_ALARM(app.ALARM[value]))

        try:
            await link.client.start_notify(link.receive, received)
        except BleakError, OSError, TimeoutError:
            # Subscription failure suppresses READY, not the selected write path.
            if self._subscription is token:
                self._subscription = None
            self.live(link)
            return
        self.live(link)
        if not link.raw and self._subscription is token:
            await self.send(link, app.READY, asyncio.Event(), track=False)

    async def stop_notify(self) -> None:
        link = self._link
        subscribed = self._subscription is not None
        self._subscription = None
        if subscribed and link and self.client is link.client and link.client.is_connected:
            await link.client.stop_notify(link.receive)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await self.start_notify()
        link = self.live()
        self._coordinator.cache_capability_controller()
        self.forward_controller_state_updates(_TEXT_RECEIVER(link.raw))

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def async_resume_session(self) -> None:
        link = self.live()
        if not link.raw:
            await self.send(link, app.RECOVER, asyncio.Event(), track=False)

    def on_disconnect(self) -> None:
        self._link = None
        self._subscription = None
        self._status = None
        self.forward_controller_state_updates(_ALARM(None))

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (ControllerStateBinarySensorSpec(_ALARM, _ALARM, _ALARM, "mdi:alarm"),)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return None if self.raw else AlarmCapability(live_check=True, resource="*")

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled or self.raw:
            raise invalid("gmmotors_302_alarm")

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.live()
        self.validate_alarm(alarm)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link = self.live()
        cancel = self._coordinator.cancel_command
        await self.send(link, app.CLEAR[0], cancel)
        await asyncio.sleep(0.05)
        await self.send(link, app.CLEAR[1], cancel)
