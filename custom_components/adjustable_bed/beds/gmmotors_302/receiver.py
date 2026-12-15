"""Service order and characteristic properties select the wire format on each link."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import ALARM_WRITE_ADMISSION, AlarmCapability
from ...codec import richmat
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


async def wait_for_cancel(cancel: asyncio.Event, seconds: float) -> None:
    if cancel.is_set():
        return
    try:
        await asyncio.wait_for(cancel.wait(), seconds)
    except TimeoutError:
        pass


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

    layout: str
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
        self._link = self._subscription = self._status = None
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
        frame: bytes | Callable[[], bytes],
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
                frame if isinstance(frame, bytes) else b"",
                command_factory=None if isinstance(frame, bytes) else frame,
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
        self._status = None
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
                self._subscription = self._status = None
            self.live(link)
            return
        self.live(link)
        if not link.raw and self._subscription is token and self.requires_notification_channel:
            self._status = 1
            await self.send(link, app.READY, asyncio.Event(), track=False)

    async def stop_notify(self) -> None:
        link = self._link
        self._status = None
        subscribed = self._subscription is not None
        self._subscription = None
        if subscribed and link and self.client is link.client and link.client.is_connected:
            await link.client.stop_notify(link.receive)

    async def async_on_connect(self, session: ControllerSession) -> None:
        link = self.live()
        recover = (
            not link.raw
            and self._coordinator.last_connected is not None
            and self._coordinator.last_disconnect_reason == "unexpected"
        )
        try:
            await self.start_notify()
        except BleakError:
            # A refused READY does not gate the independent recovery write.
            if not recover:
                raise
        self.live(link)
        if recover:
            self._status = 1
            await self.send(link, app.RECOVER, asyncio.Event(), track=False)
            self.live(link)
        self._coordinator.cache_capability_controller()
        self.forward_controller_state_updates(_TEXT_RECEIVER(link.raw))

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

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
        actions = app.ALARM_ACTIONS.get(self.layout)
        if not actions:
            return None
        return AlarmCapability(
            wake_actions=tuple(actions),
            requires_wake_action=True,
            massage=self.layout == "V4RM",
            resource="*",
        )

    def _alarm_selector(self, alarm: AlarmRequest) -> int:
        actions = app.ALARM_ACTIONS.get(self.layout)
        if not actions or alarm.weekdays or alarm.slot != 1 or alarm.mattress_side is not None:
            raise invalid("gmmotors_302_alarm")
        if not alarm.enabled:
            return 0
        if not alarm.time_provided or not 0 <= alarm.hour < 24 or not 0 <= alarm.minute < 60:
            raise invalid("gmmotors_302_alarm")
        start = alarm.reference_time
        if (alarm.hour, alarm.minute) == (start.hour, start.minute):
            raise invalid("gmmotors_302_alarm_time")
        if alarm.massage:
            if self.layout != "V4RM":
                raise invalid("gmmotors_302_alarm")
            actions = app.V4RM_WITH_MASSAGE
        if alarm.wake_action not in actions:
            raise invalid("gmmotors_302_alarm")
        return actions[alarm.wake_action]

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self._alarm_selector(alarm)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Probe once, then send both binary halves on the same receiver and subscription."""
        selector = self._alarm_selector(alarm)
        link = self.live()
        cancel = self._coordinator.cancel_command
        subscription = self._subscription
        await self.send(link, app.ALARM_QUERY, cancel, track=False)
        for _ in range(app.ALARM_POLLS):
            self.live(link)
            if self._subscription is not subscription:
                raise failed("gmmotors_302_alarm_unavailable")
            if self._status == 5 and subscription is not None:
                break
            await wait_for_cancel(cancel, app.ALARM_POLL_MS / 1000)
            if cancel.is_set():
                note_frame_skipped()
                return
        else:
            raise failed("gmmotors_302_alarm_unavailable")

        def admit() -> None:
            if self._subscription is not subscription or self._status != 5:
                raise failed("gmmotors_302_alarm_unavailable")
            if check := ALARM_WRITE_ADMISSION.get():
                check()

        # Compute the pair once, after waiting for the BLE lane. The app uses
        # local wall minutes, even across a daylight-saving transition.
        high = app.CLEAR[1]

        def first() -> bytes:
            nonlocal high
            admit()
            if not alarm.enabled:
                return app.CLEAR[0]
            start = alarm.reference_time
            now = dt_util.now()
            target = alarm.hour * 60 + alarm.minute
            day = int(target < start.hour * 60 + start.minute)
            days_left = day - (now.date() - start.date()).days
            remaining = days_left * 1440 + target - now.hour * 60 - now.minute
            if not 0 < remaining < 1440:
                raise invalid("alarm_time_passed", device_name=self._coordinator.name)
            low, high = richmat.countdown(remaining, selector)
            return low

        def second() -> bytes:
            admit()
            return high

        await self.send(link, first, cancel)
        await wait_for_cancel(cancel, app.ALARM_GAP_MS / 1000)
        await self.send(link, second, cancel)
