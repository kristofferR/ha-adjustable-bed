"""Address-bound Easy Rest P1 motion on the Okin UART runtime."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from homeassistant.components import bluetooth

from ..bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    RSSI_INVALIDATED,
    advertisement_time_marker,
)
from ..codec.okin_nframe import frame40
from ..errors import BedNotConnectedError, invalid
from ..execution import STREAM_HOLD, ExecutionCapabilities
from ..profiles import easy_rest as app
from .entity_specs import ControllerMotorHoldSpec, MotorCommandCallable, MotorControlSpec
from .okin_uart import Link, PeriodicOkinUartController
from .uart_roles import gatt_roles

if TYPE_CHECKING:
    from bleak import BleakClient
    from homeassistant.core import HomeAssistant

    from .base import BedController
    from .lifecycle import ControllerSession


def resolve_receiver(hass: HomeAssistant, address: str, client: BleakClient) -> Link:
    """Verify the selected peer's advertisement and its connected UART roles."""
    address = address.upper()
    if not client.is_connected or client.address.upper() != address:
        raise BedNotConnectedError("easy_rest_receiver")
    observations = (
        bluetooth.async_last_service_info(hass, address, connectable=True),
        bluetooth.async_last_service_info(hass, address, connectable=False),
    )
    now = advertisement_time_marker()
    advertisement = max(
        (
            info for info in observations
            if info is not None
            and info.address.upper() == address
            and info.device.address.upper() == address
            and 0 <= now - info.time <= MAX_ADVERTISEMENT_AGE_SECONDS
        ),
        key=lambda info: info.time,
        default=None,
    )
    if (
        advertisement is None
        or advertisement.rssi <= RSSI_INVALIDATED
        or not app.advertises_p1(advertisement)
    ):
        raise BedNotConnectedError("easy_rest_receiver")
    roles = gatt_roles(client.services)
    if roles is None:
        raise BedNotConnectedError("easy_rest_receiver")
    return Link(client, *roles)


def _tap(control: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await controller.hold_control(control, app.TAP_MS)

    return press


class EasyRestController(PeriodicOkinUartController):
    """One periodic sender, bound to the admitted connection generation."""

    refresh_ms = app.TICK_MS
    stop_frame = frame40(app.STOP)
    require_movement_write = True
    require_subscription_for_writes = True
    skip_busy_ticks = True
    release_unwritten_hold = True
    respect_lease_deadline = True
    _link_generation: int | None = None

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError("easy_rest_receiver")
        self._link = resolve_receiver(self._coordinator.hass, self._coordinator.address, client)

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link_generation = self._coordinator.connection_generation
        await super().async_on_connect(session)
        self._phase = asyncio.get_running_loop().time()

    def on_disconnect(self) -> None:
        self._link_generation = None
        super().on_disconnect()

    def _is_current(self, link: Link) -> bool:
        return (
            self._link_generation == self._coordinator.connection_generation
            and link.client.address.upper() == self._coordinator.address.upper()
            and super()._is_current(link)
        )

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVEMENT)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.MOVEMENT:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 0 < duration_ms <= 60000:
            raise invalid("easy_rest_hold_duration")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._held(frame40(app.MOVEMENT[control]), self.leased_hold_ms(duration_ms))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = []
        for key, control, max_angle in (
            ("back", "head", 68),
            ("legs", "foot", 45),
            ("both", "head_foot", 68),
        ):
            up, down = f"{control}_up", f"{control}_down"
            specs.append(MotorControlSpec(
                key, key, _tap(up), _tap(down), lambda ctrl: ctrl.stop_all(),
                max_angle=max_angle,
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side"),
            ))
        return tuple(specs)

    @property
    def memory_slot_count(self) -> int:
        return 0

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_feet_up(self) -> None:
        await self.hold_control("foot_up", app.TAP_MS)

    async def move_feet_down(self) -> None:
        await self.hold_control("foot_down", app.TAP_MS)

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = PeriodicOkinUartController.stop_all

    async def preset_flat(self) -> None:
        # Allow one more sender tick if the first is busy.
        await self._held(frame40(app.FLAT), app.TAP_MS + app.TICK_MS, single=True)

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory recall")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory programming")
