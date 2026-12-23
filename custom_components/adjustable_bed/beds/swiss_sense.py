"""The Spirit Adaptix, Swiss Sense and OCTO-Intelligent Home remotes."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from math import ceil
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ..codec.octo_star2 import Key, key_frame
from ..command_scheduler import note_frame_skipped
from ..const import OCTO_STAR2_CHAR_UUID, OCTO_STAR2_SERVICE_UUID
from ..errors import BedNotConnectedError
from ..execution import ExecutionCapabilities
from ..profiles import swiss_sense as app
from .base import BedController, require_controller
from .entity_specs import ControllerHoldSpec, MotorControlSpec
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_WRITABLE = frozenset({"write", "write-without-response"})


@dataclass(slots=True)
class _Link:
    client: BleakClient
    writers: tuple[BleakGATTCharacteristic, ...]
    subscribed: list[BleakGATTCharacteristic] = field(default_factory=list)


def _writers(client: BleakClient, service_uuid: str) -> Iterable[BleakGATTCharacteristic]:
    """A service's characteristics in discovery order, less those Android refuses to write."""
    return (
        char
        for service in client.services
        if service.uuid.lower() == service_uuid
        for char in service.characteristics
        if _WRITABLE.intersection(char.properties)
    )


class SwissSenseController(BedController):
    """Repeat a key while it is held. Its motors stop when the frames end."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        profile: app.Profile = app.SWISS_SENSE,
    ) -> None:
        super().__init__(coordinator)
        self._profile = profile
        self._link: _Link | None = None
        self._firmware: str | None = None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"firmware": self._firmware} if self._firmware is not None else {}

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def control_characteristic_uuid(self) -> str:
        # The apps name no characteristic. This is the one known receivers offer.
        return self._link.writers[0].uuid if self._link else OCTO_STAR2_CHAR_UUID

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.client.is_connected:
            raise BedNotConnectedError
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        writers = tuple(_writers(client, OCTO_STAR2_SERVICE_UUID))
        if not writers:
            raise BedNotConnectedError("bed_missing_service")
        link = _Link(client, writers)
        self._link = link
        self._firmware = None
        if self._profile.read_firmware:
            await self._read_firmware(session, link)
            if not session.is_current() or self._link is not link or not client.is_connected:
                raise BedNotConnectedError
        await session.async_start_notify()

    async def _read_firmware(self, session: ControllerSession, link: _Link) -> None:
        """Read DIS Firmware Revision before notifications when the profile requests it."""
        char = next(
            (
                candidate
                for service in link.client.services
                for candidate in service.characteristics
                if candidate.uuid.lower() == app.FIRMWARE_CHAR
                and "read" in candidate.properties
            ),
            None,
        )
        if char is None:
            return
        try:
            async with asyncio.timeout(5.0):
                raw = await link.client.read_gatt_char(char)
        except (BleakError, TimeoutError, OSError):
            _LOGGER.debug("Firmware revision read unavailable", exc_info=True)
            return
        if not session.is_current() or self._link is not link:
            return
        version = bytes(raw).decode("latin1").rstrip("\x00")
        self._firmware = version or None

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe as the apps do. Keys work without it and no reply is decoded."""
        await super().start_notify(callback)
        link = self._live()

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            self.forward_raw_notification(sender.uuid, bytes(data))

        for service in link.client.services:
            for char in service.characteristics:
                if char.uuid.lower() != app.NOTIFY or char in link.subscribed:
                    continue
                try:
                    await link.client.start_notify(char, receive)
                except BleakError, TimeoutError:
                    _LOGGER.debug("Reply subscription unavailable", exc_info=True)
                else:
                    link.subscribed.append(char)

    async def stop_notify(self) -> None:
        await super().stop_notify()
        link = self._link
        if link is None:
            return
        while link.subscribed and link.client.is_connected:
            await link.client.stop_notify(link.subscribed.pop())

    async def async_prepare_disconnect(self, client: BleakClient) -> None:
        for char in _writers(client, app.ALERT_SERVICE):
            await self._write(client, char, app.DISCONNECT_ALERT, asyncio.Event(), track=False)

    def on_disconnect(self) -> None:
        self._link = None
        self._firmware = None

    async def _write(
        self,
        client: BleakClient,
        char: BleakGATTCharacteristic,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        track: bool = True,
    ) -> None:
        await self._write_gatt_with_retry(
            char.uuid,
            frame,
            cancel_event=cancel,
            # The apps leave the write type to Android, which prefers no response.
            response="write-without-response" not in char.properties,
            characteristic=char,
            expected_client=client,
            settle_write=True,
            write_timeout=None if track else 1.0,
            track_command_write=track,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Send each refresh to every control characteristic, in discovery order."""
        link = self._live()
        cancel = self._coordinator.cancel_command if cancel_event is None else cancel_event
        delay_ms = self._profile.refresh_ms if repeat_delay_ms is None else repeat_delay_ms
        loop = asyncio.get_running_loop()
        next_refresh = loop.time()
        for _ in range(repeat_count):
            try:
                async with asyncio.timeout_at(next_refresh):
                    await cancel.wait()
            except TimeoutError:
                pass
            if cancel.is_set():
                note_frame_skipped()
                return
            next_refresh = loop.time() + delay_ms / 1000
            for char in link.writers:
                await self._write(link.client, char, command, cancel)

    def motor_pulse_settings(self) -> tuple[int, int]:
        return super().motor_pulse_settings()[0], self._profile.refresh_ms

    async def _move(self, motor: str, up: bool) -> None:
        key = app.MOTORS[motor][0 if up else 1]
        refreshes = (
            self.leased_hold_refreshes(self._profile.refresh_ms)
            or self.motor_pulse_settings()[0]
        )
        await self.write_command(key_frame(key), refreshes, self._profile.refresh_ms)

    async def stop_all(self) -> None:
        """Nothing to send: STOP ends the refresh, and that stops the motors."""

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        both = MotorControlSpec(
            "back_legs",
            "back_legs",
            lambda ctrl: require_controller(ctrl, SwissSenseController)._move("back_legs", True),
            lambda ctrl: require_controller(ctrl, SwissSenseController)._move("back_legs", False),
            lambda ctrl: ctrl.stop_all(),
            # Moves both motors, so either one's stop or reversal must end it.
            scheduler_resource="motor:*",
        )
        return (*super().motor_control_specs, both)

    @property
    def estimated_position_motor_groups(self) -> Mapping[str, tuple[str, ...]]:
        return {"back": ("back",), "legs": ("legs",), "back_legs": ("back", "legs")}

    async def move_back_up(self) -> None:
        await self._move("back", True)

    async def move_back_down(self) -> None:
        await self._move("back", False)

    async def move_legs_up(self) -> None:
        await self._move("legs", True)

    async def move_legs_down(self) -> None:
        await self._move("legs", False)

    move_head_up, move_head_down = move_back_up, move_back_down
    move_feet_up, move_feet_down = move_legs_up, move_legs_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise self.not_supported("a flat preset")

    @property
    def supports_memory_presets(self) -> bool:
        return False

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    program_memory = preset_memory

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self.write_command(key_frame(Key.LIGHT))

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return ("light",) if self._profile.light_hold_tap_ms is not None else ()

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if key == "toggle_light" and self._profile.light_hold_tap_ms is not None:
            return ControllerHoldSpec(
                "light", self._profile.light_hold_tap_ms, tap_before_hold=True
            )
        return None

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control != "light" or self._profile.light_hold_tap_ms is None:
            raise self.not_supported(control)
        hold_ms = self.leased_hold_ms(duration_ms)
        deadline = asyncio.get_running_loop().time() + hold_ms / 1000
        with suppress(GattWriteDeadlineExpired):
            async with gatt_write_deadline(deadline):
                await self.write_command(
                    key_frame(Key.LIGHT),
                    ceil(hold_ms / self._profile.refresh_ms),
                    self._profile.refresh_ms,
                )
