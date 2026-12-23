"""S-Matic mattress: firmness of two zones and a guarded recalibration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from ..card import CARD_FIRMNESS
from ..codec import smatic as wire
from ..codec.smatic import LEVELS, ZONES, Zone
from ..command_scheduler import copy_context_without_command
from ..controller_state import StateKey
from ..detection import is_mac_like_name
from ..errors import BedNotConnectedError, failed, invalid
from ..profiles import smatic as app
from .aireloom_adapt.mattress import MattressController
from .base import BedController, require_controller
from .cancellation import cancellable
from .entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from .builder import BuildContext
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

FIRMNESS: Final = {zone: StateKey[int | None](f"smatic_{zone}_firmness") for zone in ZONES}
CALIBRATING: Final = StateKey[bool | None]("smatic_calibrating")


@dataclass(slots=True, eq=False)
class _Link:
    client: BleakClient
    current: Callable[[], bool]
    channel: BleakGATTCharacteristic
    subscribed: bool = False
    calibrating: bool = False
    # Calibration ended, so the levels have to be read again.
    unread: bool = True
    # Set once the mattress says anything after the recalibrate frame.
    heard: asyncio.Event = field(default_factory=asyncio.Event)
    last: bytes | None = None


def _channel(client: BleakClient) -> BleakGATTCharacteristic:
    """The last characteristic that fits, as on the app's control screen."""
    matches = [
        char
        for service in client.services
        for char in service.characteristics
        if app.is_channel(char.properties)
    ]
    if not matches:
        raise BedNotConnectedError("smatic_receiver")
    return matches[-1]


class SmaticController(MattressController):
    """One mattress. Every command is a single write without a stop."""

    def __init__(self, ctx: BuildContext) -> None:
        super().__init__(ctx.coordinator)
        self._link: _Link | None = None
        self._levels: dict[Zone, int] = {}
        # The levels last written, to recognize them if the mattress echoes the frame.
        self._sent: tuple[int, int] | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        """Chosen from the live connection, so there is none before it."""
        return self._link.channel.uuid if self._link else ""

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        # Nothing sent here is private.
        return BedController._format_command_trace_payload(self, command)

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {"sent": list(self._sent)} if self._sent else {}

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        match state.get("sent"):
            case [int(shoulder), int(hip)] if shoulder in LEVELS and hip in LEVELS:
                self._sent = shoulder, hip

    # Connection

    @property
    def requires_persistent_connection(self) -> bool:
        # Its end is only reported on this link.
        return super().requires_persistent_connection or (
            self._link is not None and self._link.calibrating and self._link.heard.is_set()
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None:
            raise BedNotConnectedError
        channel = _channel(client)
        self._link = link = _Link(client, session.is_current, channel)
        await self._read_levels(link)
        self.forward_controller_state_updates(CALIBRATING(False))
        await session.async_start_notify()

    async def _read_levels(self, link: _Link) -> None:
        async with self._ble_lock, asyncio.timeout(app.OPERATION_TIMEOUT):
            data = bytes(await link.client.read_gatt_char(link.channel))
        self._live(link)
        if (levels := wire.levels(data)) is None:
            # The app offers no controls for this mattress either.
            raise BedNotConnectedError("smatic_levels")
        if self._sent and data == wire.firmness(*self._sent):
            levels = self._sent
        link.unread = False
        self._publish(levels)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if link.subscribed:
            return

        def receive(_sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if self._link is link and link.current():
                data = bytes(payload)
                self.forward_raw_notification(link.channel.uuid, data)
                self._receive(link, data)

        async with self._ble_lock, asyncio.timeout(app.OPERATION_TIMEOUT):
            await link.client.start_notify(link.channel, receive)
        self._live(link)
        link.subscribed = True

    async def stop_notify(self) -> None:
        if (link := self._link) is not None and link.subscribed and link.current():
            link.subscribed = False
            async with self._ble_lock, asyncio.timeout(app.OPERATION_TIMEOUT):
                await link.client.stop_notify(link.channel)

    def on_disconnect(self) -> None:
        if (link := self._link) is not None:
            self._link = None
            link.heard.set()
        # The levels are the last ones known. Nothing else is, once the link is gone.
        self.forward_controller_state_updates(CALIBRATING(None))

    def _live(self, expected: _Link | None = None) -> _Link:
        link = self._link
        if (
            link is None
            or expected not in (None, link)
            or self.client is not link.client
            or not link.current()
        ):
            raise BedNotConnectedError
        return link

    # Reports

    def _publish(self, levels: tuple[int, int]) -> None:
        self._levels = dict(zip(ZONES, levels, strict=True))
        self.forward_controller_state_updates(
            *(FIRMNESS[zone](level) for zone, level in self._levels.items())
        )

    def _receive(self, link: _Link, data: bytes) -> None:
        # The app drops a repeated payload, so a late one cannot undo a new level.
        if not data or data == link.last:
            return
        link.last = data
        link.heard.set()
        if data[0] == wire.CALIBRATION_STARTED:
            link.calibrating = True
            self.forward_controller_state_updates(CALIBRATING(True))
            # A link whose calibration has started is kept until it ends.
            self._coordinator.resume_disconnect_timer()
        elif data[0] == wire.CALIBRATION_ENDED:
            link.calibrating, link.unread = False, True
            # The app shows level 1 from here, and writes it. Read what the mattress has.
            self._publish((LEVELS[0], LEVELS[0]))
            self.forward_controller_state_updates(CALIBRATING(False))
            self._read_after_calibration(link)

    def _read_after_calibration(self, link: _Link) -> None:
        async def read(controller: BedController) -> None:
            if controller is self and self._link is link and link.unread:
                await self._read_levels(link)

        async def run() -> None:
            if self._link is link and link.current():
                try:
                    # Ending this also restarts the idle timer.
                    await self._coordinator.async_execute_controller_inspection(read)
                except (BleakError, ConnectionError, TimeoutError):
                    # The next change reads the levels before it sends anything.
                    _LOGGER.debug("S-Matic levels unread after calibration", exc_info=True)

        copy_context_without_command().run(
            lambda: self._coordinator.entry.async_create_background_task(
                self._coordinator.hass, run(), "smatic_calibration_ended"
            )
        )

    # Commands

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        *,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        def check() -> None:
            self._live(link)

        await self._write_gatt_with_retry(
            link.channel.uuid,
            frame,
            characteristic=link.channel,
            # Android's default for a characteristic that offers both.
            response="write-without-response" not in link.channel.properties,
            expected_client=link.client,
            before_write=check,
            on_submit=on_submit,
            on_write=on_write,
            settle_write=True,
            write_timeout=app.WRITE_TIMEOUT,
        )

    async def set_firmness(self, zone: Zone, level: int) -> None:
        """Every frame carries both zones, so the other one keeps its level."""
        link = self._live()
        if link.calibrating:
            raise invalid("smatic_calibrating")
        if link.unread:
            await self._read_levels(link)
        levels = {**self._levels, zone: level}
        sent = levels["shoulder"], levels["hip"]

        def written() -> None:
            self._sent = sent
            self._publish(sent)
            self._coordinator.save_app_state(self)

        await self._write(link, wire.firmness(*sent), on_write=written)

    async def recalibrate(self) -> None:
        """Send the frame once. The mattress reports the end, or drops the link."""
        link = self._live()
        if link.calibrating:
            raise invalid("smatic_calibrating")

        def submitted() -> None:
            # Set before the write, so a report that arrives during it counts.
            link.heard.clear()
            link.last = None
            link.calibrating = True
            self._sent = None
            self._coordinator.save_app_state(self)
            self.forward_controller_state_updates(CALIBRATING(True))

        try:
            await self._write(link, wire.RECALIBRATE, on_submit=submitted)
        except BleakError:
            # Refused. After a timeout it may still have arrived, so that stays blocked.
            if not link.heard.is_set():
                link.calibrating = False
                self.forward_controller_state_updates(CALIBRATING(False))
            raise
        try:
            async with asyncio.timeout(app.CALIBRATION_REPLY):
                await cancellable(link.heard.wait(), self._coordinator.cancel_command)
        except TimeoutError:
            raise failed("smatic_calibration_silent") from None
        self._live(link)

    # Entities

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        async def choose(controller: BedController, value: float, *, zone: Zone) -> None:
            await require_controller(controller, SmaticController).set_firmness(zone, int(value))

        return tuple(
            ControllerNumberSpec(
                str(FIRMNESS[zone]),
                str(FIRMNESS[zone]),
                FIRMNESS[zone],
                LEVELS[0],
                LEVELS[-1],
                1,
                partial(choose, zone=zone),
                # A scene sets both zones, so the second must not replace the first.
                cancel_running=False,
                card=CARD_FIRMNESS,
            )
            for zone in ZONES
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def recalibrate(controller: BedController) -> None:
            await require_controller(controller, SmaticController).recalibrate()

        return (
            ControllerButtonSpec(
                "smatic_recalibrate",
                "Recalibrate mattress",
                recalibrate,
                "mdi:tune",
                "smatic_recalibrate",
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmation_key="smatic_confirm_recalibrate",
                cancel_movement=False,
                config=True,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                str(CALIBRATING),
                "mattress_calibrating",
                CALIBRATING,
                None,
                entity_registry_enabled_default=True,
                card=CARD_FIRMNESS,
                device_class=BinarySensorDeviceClass.RUNNING,
            ),
        )


async def build_controller(ctx: BuildContext) -> SmaticController:
    names = [
        name
        for name in (ctx.advertisement_local_name, ctx.advertisement_name, ctx.live_device_name)
        if name and not is_mac_like_name(name)
    ]
    # The app checks the name again before it connects. A missing one proves nothing.
    if names and not any(map(app.matches, names)):
        raise BedNotConnectedError("smatic_receiver")
    return SmaticController(ctx)
