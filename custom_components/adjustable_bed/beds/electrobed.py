"""The ELECTROBED S3-4 app's W11 movement and K9 shortcuts."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, cast

from bleak.exc import BleakError

from ..card import CARD_PRESETS
from ..codec.ff_frame import CHARACTERISTIC_UUID
from ..command_scheduler import current_command_context, note_frame_skipped
from ..errors import BedNotConnectedError
from ..profiles.ff_frame import ELECTROBED_S3_4, ElectrobedAxis, ElectrobedProfile
from .base import BedController, ProfileExecution
from .entity_specs import ControllerButtonSpec, MotorControlSpec

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .base import ControllerSession

type _Link = tuple[BleakClient, BleakGATTCharacteristic]

_LOGGER = logging.getLogger(__name__)


def select_link(client: BleakClient | None) -> _Link:
    """Require a unique writable characteristic on the connected receiver."""
    if client is None or not client.is_connected:
        raise BedNotConnectedError
    matches = [
        characteristic
        for characteristic in client.services.characteristics.values()
        if characteristic.uuid == CHARACTERISTIC_UUID
    ]
    if len(matches) == 1 and {"write", "write-without-response"}.intersection(
        matches[0].properties
    ):
        return client, matches[0]
    raise BedNotConnectedError("electrobed_write_characteristic")


class ElectrobedController(ProfileExecution[ElectrobedProfile], BedController):
    """Send one press frame and the shared release on the same BLE link."""

    profile = ELECTROBED_S3_4

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._notify_link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return CHARACTERISTIC_UUID

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "electrobed_rise",
                "Rise",
                lambda ctrl: cast(ElectrobedController, ctrl)._move("lift", True),
                "mdi:arrow-up-bold",
                "electrobed_rise",
                invalidates_position=True,
                card=CARD_PRESETS,
            ),
            ControllerButtonSpec(
                "electrobed_decline",
                "Decline",
                lambda ctrl: cast(ElectrobedController, ctrl)._move("lift", False),
                "mdi:arrow-down-bold",
                "electrobed_decline",
                invalidates_position=True,
                card=CARD_PRESETS,
            ),
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(axis: ElectrobedAxis) -> MotorControlSpec:
            return MotorControlSpec(
                key=axis,
                translation_key=axis,
                open_fn=lambda ctrl: cast(ElectrobedController, ctrl)._move(axis, True),
                close_fn=lambda ctrl: cast(ElectrobedController, ctrl)._move(axis, False),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                stop_scope="side",
                timed_move_fn=lambda ctrl, up, duration_ms: cast(ElectrobedController, ctrl)._move(
                    axis, up, duration_ms
                ),
            )

        return tuple(spec(axis) for axis in self.profile.movement)

    async def async_discover_capabilities(self) -> None:
        select_link(self.client)

    async def async_on_connect(self, session: ControllerSession) -> None:
        # The app subscribes on discovery. Its manual command guard does not
        # depend on any notification, descriptor result or startup reply.
        try:
            await self.start_notify()
        except BleakError:
            _LOGGER.debug("Could not subscribe to ELECTROBED notifications", exc_info=True)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client, characteristic = select_link(self.client)
        link = (client, characteristic)
        if "notify" not in characteristic.properties or self._notify_link == link:
            return

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._notify_link == link and self.client is client and client.is_connected:
                self.forward_raw_notification(CHARACTERISTIC_UUID, bytes(data))

        await client.start_notify(characteristic, receive)
        self._notify_link = link

    async def stop_notify(self) -> None:
        link, self._notify_link = self._notify_link, None
        if link is not None:
            client, characteristic = link
            if client is self.client and client.is_connected:
                await client.stop_notify(characteristic)

    def on_disconnect(self) -> None:
        self._notify_link = None

    async def _write(
        self,
        link: _Link,
        command: bytes,
        cancel_event: asyncio.Event | None = None,
        *,
        cleanup: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        client, characteristic = link
        await self._write_gatt_with_retry(
            CHARACTERISTIC_UUID,
            command,
            repeat_delay_ms=0,
            cancel_event=cancel_event,
            # Android's characteristic default prefers write without response
            # whenever that property is present, including on dual-mode links.
            response="write-without-response" not in characteristic.properties,
            characteristic=characteristic,
            expected_client=client,
            track_command_write=not cleanup,
            settle_write=True,
            write_timeout=5,
            on_submit=on_submit,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1:
            raise self.not_supported("repeated writes")
        await self._write(select_link(self.client), command, cancel_event)

    async def _release(self, link: _Link) -> None:
        await self._write(link, self.profile.stop, asyncio.Event(), cleanup=True)
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def _move(self, axis: ElectrobedAxis, up: bool, duration_ms: int | None = None) -> None:
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        link = select_link(self.client)
        duration = self.profile.press_ms if duration_ms is None else duration_ms
        loop = asyncio.get_running_loop()
        deadline: float | None = None

        def start_hold() -> None:
            nonlocal deadline
            deadline = loop.time() + duration / 1000

        async with self.releasing(lambda: self._release(link)):
            await self._write(
                link, self.profile.movement[axis][0 if up else 1], cancel, on_submit=start_hold
            )
            if deadline is not None and deadline > loop.time():
                with suppress(TimeoutError):
                    async with asyncio.timeout_at(deadline):
                        await cancel.wait()

    async def stop_all(self) -> None:
        await self._write(select_link(self.client), self.profile.stop, asyncio.Event())

    async def move_back_up(self) -> None:
        await self._move("back", True)

    async def move_back_down(self) -> None:
        await self._move("back", False)

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self._move("legs", True)

    async def move_legs_down(self) -> None:
        await self._move("legs", False)

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_head_up(self) -> None:
        raise self.not_supported("head movement")

    async def move_head_down(self) -> None:
        raise self.not_supported("head movement")

    async def move_head_stop(self) -> None:
        raise self.not_supported("head movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("feet movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("feet movement")

    async def move_feet_stop(self) -> None:
        raise self.not_supported("feet movement")

    async def preset_flat(self) -> None:
        await self.write_command(self.profile.flat)

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")
