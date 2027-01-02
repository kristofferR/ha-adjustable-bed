"""Listen for Massage Mattress reports without sending device commands."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfTime

from ..card import CARD_MASSAGE
from ..codec import massage_mattress as wire
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError
from ..profiles import massage_mattress as app
from ..state_keys import MASSAGE_TIMER_MINUTES
from .aireloom_adapt.mattress import MattressController
from .entity_specs import ControllerStateSensorSpec, massage_timer_sensor_spec

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

PROGRAM: Final = StateKey[str | None]("massage_mattress_program")
INTENSITY: Final = StateKey[int | None]("massage_mattress_intensity")
TIME: Final = StateKey[int | None]("massage_mattress_time")
FIRMWARE: Final = StateKey[str | None]("massage_mattress_firmware")
HISTORY: Final = StateKey[str | None]("massage_mattress_history")
DAILY_MINUTES: Final = StateKey[dict[str, dict[str, int]] | None]("massage_daily_minutes")

_SENSORS: Final = (
    ControllerStateSensorSpec(
        PROGRAM,
        PROGRAM,
        PROGRAM,
        "mdi:spa",
        entity_registry_enabled_default=True,
        entity_category=None,
        card=CARD_MASSAGE,
    ),
    ControllerStateSensorSpec(
        INTENSITY,
        INTENSITY,
        INTENSITY,
        "mdi:vibrate",
        entity_registry_enabled_default=True,
        entity_category=None,
        card=CARD_MASSAGE,
    ),
    massage_timer_sensor_spec(
        "massage_mattress_timer", "massage_mattress_timer", MASSAGE_TIMER_MINUTES, card=CARD_MASSAGE
    ),
    ControllerStateSensorSpec(
        TIME,
        TIME,
        TIME,
        "mdi:timer-outline",
        UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        entity_registry_enabled_default=True,
        entity_category=None,
        card=CARD_MASSAGE,
    ),
    ControllerStateSensorSpec(FIRMWARE, FIRMWARE, FIRMWARE, "mdi:chip"),
    ControllerStateSensorSpec(
        HISTORY, HISTORY, HISTORY, "mdi:history", attribute_keys=(DAILY_MINUTES,)
    ),
)


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    subscribed: list[BleakGATTCharacteristic] = field(default_factory=list)

    async def close(self) -> None:
        for channel in self.subscribed:
            if self.client.is_connected:
                with suppress(BleakError, TimeoutError):
                    await self.client.stop_notify(channel)


class MassageMattressController(MattressController):
    """The app subscribes to every FFE1, without filtering on its service."""

    _link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return ""

    @property
    def requests_connection_recovery(self) -> bool:
        """There is no command to reestablish a dropped subscription."""
        return True

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return _SENSORS

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._current(self._link):
                return
            self.on_disconnect()
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError
            link = self._link = _Link(client, self._coordinator.connection_generation)

            def receive(_sender: BleakGATTCharacteristic, payload: bytearray) -> None:
                if self._current(link):
                    self._receive(bytes(payload))

            try:
                for service in client.services:
                    for channel in service.characteristics:
                        if channel.uuid.lower() != wire.NOTIFY or not {
                            "notify",
                            "indicate",
                        }.intersection(channel.properties):
                            continue
                        await client.start_notify(channel, receive)
                        link.subscribed.append(channel)
                        if not self._current(link):
                            raise BedNotConnectedError
                if not link.subscribed:
                    raise BedNotConnectedError("massage_mattress_receiver")
            except BaseException:
                self.on_disconnect()
                await link.close()
                raise

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            if (link := self._link) is not None:
                self.on_disconnect()
                await link.close()

    def on_disconnect(self) -> None:
        if self._link is not None:
            self._link = None
            self.forward_controller_state_updates(
                *(StateUpdate(spec.state_key, None) for spec in _SENSORS), DAILY_MINUTES(None)
            )

    def _receive(self, data: bytes) -> None:
        self.forward_raw_notification(wire.NOTIFY, data, log_payload=False)
        report = wire.parse(data)
        if isinstance(report, wire.Settings):
            changes = [
                PROGRAM("Off" if report.mode == 0 else app.PROGRAMS.get(report.mode)),
                INTENSITY(report.intensity if report.intensity in app.INTENSITIES else None),
                MASSAGE_TIMER_MINUTES(app.TIMER_MINUTES.get(report.timer)),
            ]
            if report.seconds is not None:
                changes.append(TIME(report.seconds))
            self.forward_controller_state_updates(*changes)
        elif isinstance(report, str):
            self.forward_controller_state_update(FIRMWARE, report)
        elif report:
            # Only this packet, never a shared or persistent history across devices.
            days = {
                row.day.isoformat(): dict(zip(app.PROGRAMS.values(), row.minutes, strict=True))
                for row in report
            }
            self.forward_controller_state_updates(HISTORY(max(days)), DAILY_MINUTES(days))
