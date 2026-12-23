"""Emma Motion mattress: smart mode, one-step firmness and what the bed reports."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from ..ble_auth import is_ble_authentication_error
from ..card import CARD_FIRMNESS
from ..codec import emma_motion as wire
from ..codec.emma_motion import ZONES, Zone
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, failed, invalid
from ..profiles import emma_motion as app
from .aireloom_adapt.mattress import MattressController
from .base import BedController, require_controller
from .cancellation import cancellable
from .entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    sleep_flag_binary_sensor_spec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from .builder import BuildContext
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

SMART_MODE: Final = StateKey[bool | None]("emma_motion_smart_mode")
POSTURE: Final = StateKey[str | None]("emma_motion_posture")
OCCUPIED: Final = StateKey[bool | None]("emma_motion_occupied")
CURRENT: Final = {zone: StateKey[int | None](f"emma_motion_{zone}_firmness") for zone in ZONES}
TARGET: Final = {zone: StateKey[int | None](f"emma_motion_{zone}_target") for zone in ZONES}
CALIBRATING: Final = StateKey[bool | None]("emma_motion_calibrating")
FAULT: Final = StateKey[str | None]("emma_motion_fault")
FIRMWARE: Final = StateKey[str | None]("emma_motion_firmware")
MODEL: Final = StateKey[str | None]("emma_motion_model")
# What the mattress only reports while connected.
_LIVE: Final = (
    SMART_MODE, POSTURE, OCCUPIED, *CURRENT.values(), *TARGET.values(), CALIBRATING, FAULT
)


@dataclass(slots=True, eq=False)
class _Link:
    client: BleakClient
    current: Callable[[], bool]
    channels: dict[str, BleakGATTCharacteristic]
    hardware: app.Hardware
    subscribed: set[str] = field(default_factory=set)
    state: wire.State | None = None
    inventory: tuple[str, str] | None = None
    # Answers of the setup channel, by the request they belong to.
    results: dict[int, bool] = field(default_factory=dict)
    changed: asyncio.Event = field(default_factory=asyncio.Event)


class EmmaMotionController(MattressController):
    """One mattress. Every command is a single write without a stop."""

    def __init__(self, ctx: BuildContext) -> None:
        super().__init__(ctx.coordinator)
        self._link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.LEVEL

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"hardware": self._link.hardware.name if self._link else None}

    @property
    def startup_verifies_control_access(self) -> bool:
        # The mattress can accept a subscription and still refuse a command.
        return False

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        # Nothing sent here is private.
        return BedController._format_command_trace_payload(self, command)

    # Connection

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None:
            raise BedNotConnectedError
        service = client.services.get_service(wire.SERVICE)
        channels = {c.uuid.lower(): c for c in service.characteristics} if service else {}
        if not channels.keys() >= {wire.STATE, wire.ERROR, wire.LEVEL}:
            raise BedNotConnectedError("emma_motion_receiver")
        self._link = link = _Link(client, session.is_current, channels, app.hardware(channels))
        await asyncio.sleep(app.SUBSCRIBE_DELAY)
        await session.async_start_notify()
        if wire.SETUP in link.subscribed and FIRMWARE not in self._coordinator.controller_state:
            try:
                await self._write(
                    link, app.Command(wire.SETUP, wire.INVENTORY_REQUEST), startup=True
                )
            except (BleakError, TimeoutError) as err:
                if is_ble_authentication_error(err):
                    raise
                _LOGGER.debug("Emma Motion inventory request failed", exc_info=True)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        for uuid in (wire.STATE, wire.ERROR):
            await self._subscribe(link, uuid)
        if wire.SETUP not in link.channels:
            return
        try:
            await self._subscribe(link, wire.SETUP)
        except (BleakError, TimeoutError) as err:
            if is_ble_authentication_error(err):
                raise
            # The app takes commands before this subscription, and without it.
            _LOGGER.debug("Emma Motion setup channel unavailable", exc_info=True)

    async def _subscribe(self, link: _Link, uuid: str) -> None:
        if uuid in link.subscribed:
            return

        def receive(_sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if self._link is link and link.current():
                data = bytes(payload)
                self.forward_raw_notification(uuid, data, log_payload=uuid not in wire.PRIVATE)
                self._receive(link, uuid, data)

        async with self._ble_lock, asyncio.timeout(app.SUBSCRIBE_TIMEOUT):
            await link.client.start_notify(link.channels[uuid], receive)
        self._live(link)
        link.subscribed.add(uuid)

    async def stop_notify(self) -> None:
        if (link := self._link) is None or not link.current():
            return
        for uuid in tuple(link.subscribed):
            link.subscribed.discard(uuid)
            async with self._ble_lock, asyncio.timeout(app.WRITE_TIMEOUT):
                await link.client.stop_notify(link.channels[uuid])

    def on_disconnect(self) -> None:
        if (link := self._link) is not None:
            self._link = None
            link.changed.set()
        self.forward_controller_state_updates(*(key(None) for key in _LIVE))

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

    def _receive(self, link: _Link, uuid: str, data: bytes) -> None:
        if uuid == wire.STATE:
            if (state := wire.state(data)) is None:
                return
            link.state = state
            self.forward_controller_state_updates(
                SMART_MODE(state.smart_mode),
                POSTURE(state.posture),
                OCCUPIED(state.posture != wire.POSTURES[0]),
                *(CURRENT[zone](state.current[zone]) for zone in ZONES),
                *(TARGET[zone](state.target[zone]) for zone in ZONES),
                CALIBRATING(state.calibrating),
            )
        elif uuid == wire.ERROR:
            if (fault := wire.error(data)) is not None:
                self.forward_controller_state_updates(FAULT(fault))
        elif (inventory := wire.inventory(data)) is not None:
            link.inventory = inventory
        elif (result := wire.result(data)) is not None:
            request, succeeded = result
            link.results[request] = succeeded
            # The app holds the inventory until the mattress confirms it.
            if request == wire.INVENTORY_REQUEST[0] and succeeded and link.inventory:
                model, version = link.inventory
                self.forward_controller_state_updates(MODEL(model), FIRMWARE(version))
        link.changed.set()

    async def _wait[T](self, link: _Link, ready: Callable[[], T | None]) -> T:
        """Return the first report that satisfies ``ready``, or raise TimeoutError."""
        async with asyncio.timeout(app.REPORT_TIMEOUT):
            while (value := ready()) is None:
                link.changed.clear()
                await cancellable(link.changed.wait(), self._coordinator.cancel_command)
                self._live(link)
        return value

    async def _reported(self, link: _Link) -> wire.State:
        try:
            return await self._wait(link, lambda: link.state)
        except TimeoutError:
            raise invalid("emma_motion_no_report") from None

    # Commands

    async def _write(
        self,
        link: _Link,
        command: app.Command,
        *,
        startup: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        self._live(link)
        char = link.channels.get(command.characteristic)
        if char is None:
            raise BedNotConnectedError("emma_motion_receiver")

        written = False

        def check() -> None:
            self._live(link)

        def accepted() -> None:
            nonlocal written
            written = True

        await self._write_gatt_with_retry(
            command.characteristic,
            command.data,
            characteristic=char,
            response=True,
            expected_client=link.client,
            before_write=check,
            on_submit=on_submit,
            on_write=accepted,
            settle_write=True,
            write_timeout=app.WRITE_TIMEOUT,
            track_command_write=not startup,
            cancel_event=asyncio.Event() if startup else None,
        )
        if written and not startup:
            await self._coordinator.async_note_control_access_succeeded()

    async def set_smart_mode(self, on: bool) -> None:
        """The mattress only toggles, so the reported state decides whether to send."""
        link = self._live()
        if (await self._reported(link)).smart_mode is on:
            return

        def submitted() -> None:
            # Only a report made after the toggle counts, now and for the next command.
            link.state = None

        await self._write(link, link.hardware.smart_mode, on_submit=submitted)

        def confirmed() -> bool | None:
            return True if link.state is not None and link.state.smart_mode is on else None

        try:
            await self._wait(link, confirmed)
        except TimeoutError:
            raise failed("emma_motion_smart_mode") from None

    async def step(self, zone: Zone, *, firmer: bool) -> None:
        link = self._live()
        state = await self._reported(link)
        if not state.smart_mode:
            raise invalid("emma_motion_smart_mode_off")
        if state.posture == wire.POSTURES[0]:
            raise invalid("emma_motion_empty")
        await self._write(link, app.Command(wire.LEVEL, wire.level_step(zone, firmer=firmer)))

    async def reset_mattress(self) -> None:
        link = self._live()
        await self._write(link, link.hardware.reset)

    async def remove_other_devices(self) -> None:
        """The first hardware confirms with the write itself, the second with a reply."""
        link = self._live()
        command = link.hardware.remove_devices
        request = command.data[0]
        link.results.pop(request, None)
        await self._write(link, command)
        if command.characteristic != wire.SETUP:
            return
        try:
            removed = await self._wait(link, lambda: link.results.get(request))
        except TimeoutError:
            raise failed("emma_motion_remove_unconfirmed") from None
        if not removed:
            raise failed("emma_motion_remove_refused")

    # Entities

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        async def set_mode(controller: BedController, on: bool) -> None:
            await require_controller(controller, EmmaMotionController).set_smart_mode(on)

        return (
            ControllerSwitchSpec(
                str(SMART_MODE),
                "mattress_smart_mode",
                set_mode,
                SMART_MODE,
                icon="mdi:auto-mode",
                cancel_running=False,
                card=CARD_FIRMNESS,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def step(controller: BedController, *, zone: Zone, firmer: bool) -> None:
            await require_controller(controller, EmmaMotionController).step(zone, firmer=firmer)

        async def reset(controller: BedController) -> None:
            await require_controller(controller, EmmaMotionController).reset_mattress()

        async def remove(controller: BedController) -> None:
            await require_controller(controller, EmmaMotionController).remove_other_devices()

        return (
            *(
                ControllerButtonSpec(
                    key := f"emma_motion_{zone}_{direction}",
                    f"{zone.capitalize()} {direction}",
                    partial(step, zone=zone, firmer=direction == "firmer"),
                    "mdi:plus" if direction == "firmer" else "mdi:minus",
                    key,
                    # Each press is one more step, so a second never replaces the first.
                    cancel_movement=False,
                    card=CARD_FIRMNESS,
                )
                for zone in ZONES
                for direction in ("softer", "firmer")
            ),
            ControllerButtonSpec(
                "emma_motion_reset",
                "Factory reset",
                reset,
                "mdi:alert-octagon-outline",
                "factory_reset",
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmation_key="emma_motion_confirm_reset",
                config=True,
                entity_registry_enabled_default=False,
            ),
            ControllerButtonSpec(
                "emma_motion_remove_devices",
                "Remove other paired devices",
                remove,
                "mdi:cellphone-remove",
                "emma_motion_remove_devices",
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmation_key="emma_motion_confirm_remove",
                config=True,
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                str(POSTURE),
                str(POSTURE),
                POSTURE,
                "mdi:human",
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
            ),
            *(
                ControllerStateSensorSpec(
                    str(CURRENT[zone]),
                    str(CURRENT[zone]),
                    CURRENT[zone],
                    "mdi:gauge",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                    card=CARD_FIRMNESS,
                )
                for zone in ZONES
            ),
            *(
                ControllerStateSensorSpec(
                    str(TARGET[zone]), str(TARGET[zone]), TARGET[zone], "mdi:target"
                )
                for zone in ZONES
            ),
            ControllerStateSensorSpec(
                str(FAULT),
                str(FAULT),
                FAULT,
                "mdi:alert-circle-outline",
                entity_registry_enabled_default=True,
            ),
            ControllerStateSensorSpec(
                str(FIRMWARE), str(FIRMWARE), FIRMWARE, "mdi:chip", attribute_keys=(MODEL,)
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            sleep_flag_binary_sensor_spec("bed_presence", str(OCCUPIED), OCCUPIED),
            ControllerStateBinarySensorSpec(
                str(CALIBRATING),
                "mattress_calibrating",
                CALIBRATING,
                None,
                card=CARD_FIRMNESS,
                device_class=BinarySensorDeviceClass.RUNNING,
            ),
        )


async def build_controller(ctx: BuildContext) -> EmmaMotionController:
    return EmmaMotionController(ctx)
