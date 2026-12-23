"""Lenart motorized wall bed: Open and Close run on by themselves until Stop."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError, BleakGATTProtocolError, BleakGATTProtocolErrorCode
from homeassistant.util import dt as dt_util

from ..app_session import app_session
from ..codec import lenart_wall_bed as codec
from ..codec.lenart_wall_bed import Command
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..profiles import lenart_wall_bed as app
from .base import BedController, require_controller
from .cancellation import settled
from .entity_specs import ControllerButtonSpec, ControllerStateSensorSpec, MotorControlSpec

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

VERSION: Final = StateKey[int | None]("lenart_wall_bed_version")
CYCLES: Final = StateKey[int | None]("lenart_wall_bed_cycles")
# Host-side bound: a read or write that stalls must not hold back Stop.
_IO_TIMEOUT_S: Final = 2.0


@dataclass
class _Log:
    """The last downloaded event log, kept across connections for diagnostics."""

    events: tuple[codec.Event, ...] = ()


@dataclass(slots=True)
class _Link:
    client: BleakClient
    is_current: Callable[[], bool]
    # None until the controller reports a version.
    version: int | None = None


def _ends_log(error: Exception) -> bool:
    """Whether the bed refused a read because it has no more records (GATT error 14)."""
    return (
        isinstance(error, BleakGATTProtocolError)
        and error.code is BleakGATTProtocolErrorCode.UNLIKELY_ERROR
        # An ESPHome proxy passes the code on only in its message.
        or " error=14 " in str(error)
    )


class LenartWallBedController(BedController):
    """Each press sends one command and the clock. The app never stops the bed itself."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._state: bytes | None = None
        self._log = app_session(
            coordinator.hass, str(coordinator.address), ("lenart_wall_bed",), _Log
        )

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.COMMAND

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({codec.EVENTS})  # Every read moves on to the next record.

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        """What the app itself does not explain: the state bytes and the event codes."""
        return {
            "version": self._coordinator.controller_state.get(VERSION),
            "state": self._state.hex() if self._state is not None else None,
            "events": [{**event._asdict(), "label": event.label} for event in self._log.events],
        }

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Read the controller version, then subscribe, whatever the version is."""
        self._link = None
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        service = client.services.get_service(codec.SERVICE)
        if service is None or any(
            (char := service.get_characteristic(uuid)) is None
            or "write-without-response" not in char.properties
            for uuid in (codec.COMMAND, codec.CLOCK)
        ):
            raise BedNotConnectedError("bed_missing_service")
        self._link = link = _Link(client, session.is_current)
        await self._read_version(link)
        await session.async_start_notify()

    async def _read(self, link: _Link, char_uuid: str) -> bytes:
        async with asyncio.timeout(_IO_TIMEOUT_S), self._ble_lock:
            return bytes(await link.client.read_gatt_char(char_uuid))

    async def _read_version(self, link: _Link) -> None:
        try:
            raw = await self._read(link, codec.VERSION)
        except BleakError, TimeoutError:
            _LOGGER.debug("Could not read the controller version", exc_info=True)
            raw = b""
        link.version = codec.parse_version(raw)
        self.forward_controller_state_update(VERSION, link.version)

    async def async_after_connect(self, session: ControllerSession) -> None:
        if self._supported(link := self._live()):
            await self._read_cycles(link)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True  # The app reads no Device Information.

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            self._state = bytes(data)
            self.forward_raw_notification(codec.STATE, self._state)

        try:
            await self._live().client.start_notify(codec.STATE, receive)
        except BleakError, TimeoutError:
            # The app only logs this state, so the bed is controllable without it.
            _LOGGER.debug("State subscription unavailable", exc_info=True)

    async def stop_notify(self) -> None:
        await super().stop_notify()
        if (link := self._link) is not None and link.client.is_connected:
            with suppress(BleakError):
                await link.client.stop_notify(codec.STATE)

    def on_disconnect(self) -> None:
        self._link = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.is_current():
            raise BedNotConnectedError
        return link

    @staticmethod
    def _supported(link: _Link) -> bool:
        return link.version == app.CONTROLLER_VERSION

    async def _write(
        self,
        link: _Link,
        char_uuid: str,
        data: bytes,
        cancel: asyncio.Event,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        def check_link() -> None:
            if self._live() is not link:
                raise BedNotConnectedError

        await self._write_gatt_with_retry(
            char_uuid,
            data,
            cancel_event=cancel,
            response=False,
            expected_client=link.client,
            before_write=check_link,
            settle_write=True,
            write_timeout=_IO_TIMEOUT_S,
            on_write=on_write,
        )

    async def send(self, action: Command, cancel: asyncio.Event | None = None) -> None:
        """Send one command, then the clock that the app writes after each of them."""
        link = self._live()
        if link.version is None:
            # One failed read must not lock out Stop for the whole connection.
            await self._read_version(link)
        if not self._supported(link):
            # Another controller may use these bytes for something else, Stop included.
            raise invalid(
                "lenart_wall_bed_version",
                version="?" if link.version is None else link.version,
                supported=app.CONTROLLER_VERSION,
            )
        sent = False

        def mark_sent() -> None:
            nonlocal sent
            sent = True

        try:
            await self._write(
                link,
                codec.COMMAND,
                codec.command(action),
                self._coordinator.cancel_command if cancel is None else cancel,
                mark_sent,
            )
        finally:
            if sent:
                # The bed already has the command, so a Stop waits for its clock.
                clock = codec.clock(dt_util.utcnow())
                await settled(self._write(link, codec.CLOCK, clock, asyncio.Event()))

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    async def _read_cycles(self, link: _Link) -> None:
        try:
            raw = await self._read(link, codec.CYCLES)
        except BleakError, TimeoutError:
            _LOGGER.debug("Could not read the cycle count", exc_info=True)
            raw = b""
        self.forward_controller_state_update(CYCLES, codec.parse_cycles(raw))

    async def _read_event(self, link: _Link) -> codec.Event | None:
        for attempt in range(1, app.EVENT_ATTEMPTS + 1):
            try:
                return codec.parse_event(await self._read(link, codec.EVENTS))
            except (BleakError, TimeoutError) as error:
                if _ends_log(error):
                    return None
                if attempt == app.EVENT_ATTEMPTS:
                    raise
            await asyncio.sleep(app.EVENT_RETRY_SECONDS)
        return None

    async def read_records(self) -> None:
        """Read the cycle count and download the event log, as the app's Info screen does."""
        link = self._live()
        if not self._supported(link):
            return
        cancel = self._coordinator.cancel_command
        await self._read_cycles(link)
        events: list[codec.Event] = []
        while len(events) < app.MAX_EVENTS:
            if cancel.is_set():
                return
            if (event := await self._read_event(link)) is None:
                break
            events.append(event)
        self._log.events = tuple(events)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            MotorControlSpec(
                "wall_bed",
                "wall_bed",
                lambda ctrl: require_controller(ctrl, LenartWallBedController).send(Command.OPEN),
                lambda ctrl: require_controller(ctrl, LenartWallBedController).send(Command.CLOSE),
                lambda ctrl: ctrl.stop_all(),
                stop_scope="side",
                single_press=True,
            ),
        )

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        raise self.not_supported("timed movement")

    async def stop_all(self) -> None:
        await self.send(Command.STOP, asyncio.Event())

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def calibrate(controller: BedController) -> None:
            await require_controller(controller, LenartWallBedController).send(Command.CALIBRATE)

        async def read_records(controller: BedController) -> None:
            await require_controller(controller, LenartWallBedController).read_records()

        return (
            ControllerButtonSpec(
                "calibrate",
                "Calibrate",
                calibrate,
                "mdi:tune-vertical",
                translation_key="lenart_wall_bed_calibrate",
                requires_confirmation=True,
                enforce_confirmation=True,
                config=True,
                entity_registry_enabled_default=False,
            ),
            ControllerButtonSpec(
                "read_records",
                "Read cycle count and event log",
                read_records,
                "mdi:refresh",
                translation_key="lenart_wall_bed_read_records",
                diagnostic=True,
                inspection=True,
                cancel_movement=False,
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(CYCLES, CYCLES, CYCLES, "mdi:counter"),
            ControllerStateSensorSpec(VERSION, VERSION, VERSION, "mdi:chip"),
        )

    # A wall bed has no sections, presets or memory.

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def _no_section(self) -> None:
        raise self.not_supported("bed sections")

    move_head_up = move_head_down = move_back_up = move_back_down = _no_section
    move_legs_up = move_legs_down = move_feet_up = move_feet_down = _no_section
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = _no_section
    preset_flat = _no_section

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    program_memory = preset_memory
