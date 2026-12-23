"""The AHB MyBed mattress pump: one firmness target per side and its live pressure."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from ...card import CARD_FIRMNESS
from ...codec import ahb_mybed as wire
from ...codec.ahb_mybed import SIDES, Side
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...profiles.ahb_mybed import PUMP
from ..aireloom_adapt.mattress import MattressController
from ..base import BedController, require_controller
from ..cancellation import attempt_all
from ..entity_specs import (
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
TARGET: Final = {side: StateKey[int | None](f"ahb_mybed_{side}_firmness") for side in SIDES}
PRESSURE: Final = {side: StateKey[int | None](f"ahb_mybed_{side}_pressure") for side in SIDES}
LEVEL: Final = {side: StateKey[str | None](f"ahb_mybed_{side}_firmness_level") for side in SIDES}
ADJUSTING: Final = {side: StateKey[bool | None](f"ahb_mybed_{side}_adjusting") for side in SIDES}


async def _set(ctrl: BedController, value: float, *, side: Side) -> None:
    await require_controller(ctrl, MyBedPump).set_firmness(side, value)


class MyBedPump(MattressController):
    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: BleakClient | None = None
        self._stream = wire.PumpStream()
        self._report: wire.PumpReport | None = None
        # When a side's reported pressure can stand in for its target again.
        self._settled_at: dict[Side, float] = {}

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.PUMP_CHAR

    # These commands hold nothing private, so support bundles can show them.
    _format_command_trace_payload = BedController._format_command_trace_payload

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 0

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                key,
                key,
                key,
                PUMP.minimum,
                PUMP.maximum,
                PUMP.step,
                partial(_set, side=side),
                cancel_running=False,
                card=CARD_FIRMNESS,
            )
            for side, key in TARGET.items()
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                key,
                key,
                key,
                icon,
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
            )
            for side in SIDES
            for key, icon in ((PRESSURE[side], "mdi:gauge"), (LEVEL[side], "mdi:bed-king-outline"))
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            ControllerStateBinarySensorSpec(
                key,
                key,
                key,
                None,
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
                device_class=BinarySensorDeviceClass.RUNNING,
            )
            for key in ADJUSTING.values()
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        report = self._report
        return {
            "pump_state": int(report.state) if report else None,
            "memory_pressure": dict(report.memory) if report else None,
        }

    def _is_current(self, link: BleakClient) -> bool:
        return self._link is link and self.client is link and link.is_connected

    def _live(self) -> BleakClient:
        link = self._link
        if link is None or not self._is_current(link):
            raise BedNotConnectedError
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        self.on_disconnect()
        self._link = client
        try:
            async with self.ble_lock:
                await client.start_notify(wire.PUMP_CHAR, partial(self._receive, client))
        except BleakError:
            # The app's commands do not depend on the reports.
            _LOGGER.warning("The mattress pump did not accept the pressure subscription")

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not self._is_current(link):
            return
        self.on_disconnect()
        try:
            async with self.ble_lock:
                await link.stop_notify(wire.PUMP_CHAR)
        except BleakError:
            _LOGGER.debug("Unable to unsubscribe from the mattress pump", exc_info=True)

    def _receive(self, link: BleakClient, _: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._is_current(link):
            return
        self.forward_raw_notification(wire.PUMP_CHAR, bytes(data))
        for report in self._stream.feed(bytes(data)):
            self._publish(report)

    def _publish(self, report: wire.PumpReport) -> None:
        self._report = report
        now = asyncio.get_running_loop().time()
        updates: list[StateUpdate] = []
        for side in SIDES:
            pressure = report.pressure[side]
            adjusting = report.adjusting(side)
            updates += (
                PRESSURE[side](pressure),
                LEVEL[side](PUMP.band(pressure)),
                ADJUSTING[side](adjusting),
            )
            if adjusting:
                self._settled_at[side] = now + PUMP.settle
            elif now >= self._settled_at.get(side, now):
                updates.append(TARGET[side](PUMP.snap(pressure)))
        self.forward_controller_state_updates(*updates)
        if report.running:
            # The app keeps the link until the pump is done. Knowing that it still
            # runs is what puts a stop before the next target.
            self._coordinator.resume_disconnect_timer()

    def on_disconnect(self) -> None:
        self._link = None
        self._stream = wire.PumpStream()
        self._report = None
        self._settled_at.clear()
        self.forward_controller_state_updates(
            *(
                key(None)
                for keys in (TARGET, PRESSURE, LEVEL, ADJUSTING)
                for key in keys.values()
            )
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        await self._write_gatt_with_retry(
            wire.PUMP_CHAR,
            command,
            repeat_count,
            repeat_delay_ms,
            cancel_event,
            expected_client=self._live(),
            settle_write=True,
            on_write=on_write,
        )

    async def set_firmness(self, side: Side, value: float) -> None:
        if value not in range(PUMP.minimum, PUMP.maximum + 1, PUMP.step):
            raise invalid(
                "value_out_of_range", min=PUMP.minimum, max=PUMP.maximum, step=PUMP.step
            )
        link = self._live()
        # A new link has not said yet whether the pump runs.
        await self.await_report(lambda: self._report is not None)
        if not self._is_current(link):
            raise BedNotConnectedError

        def accepted() -> None:
            self._settled_at[side] = asyncio.get_running_loop().time() + PUMP.settle

        with self.sent_state(
            TARGET[side](int(value)), is_current=partial(self._is_current, link)
        ):
            # The app stops the side it is about to set, whichever side is running.
            if self._report is not None and self._report.running:
                await self.write_command(wire.stop(side))
            await self.write_command(wire.set_firmness(side, int(value)), on_write=accepted)

    async def stop_all(self) -> None:
        await attempt_all(
            partial(self.write_command, wire.stop(side), cancel_event=asyncio.Event())
            for side in SIDES
        )
