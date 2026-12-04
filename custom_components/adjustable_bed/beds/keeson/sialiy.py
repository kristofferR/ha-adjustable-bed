"""SIALIY bedding controls on the manually selected receiver."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...command_scheduler import note_frame_skipped
from ...const import KEESON_BASE_NOTIFY_CHAR_UUID, KEESON_VARIANT_SIALIY
from ...errors import BedNotConnectedError
from ..cancellation import settled
from ..ore_comfort_bed import OreComfortBedController, resolve_roles
from .qualified import WRITE_TIMEOUT

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    response: bool


def select_writer(client: BleakClient, address: str) -> tuple[BleakGATTCharacteristic, bool]:
    """Resolve the stock app's last writer and require the receive role too."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError
    writer, receiver = resolve_roles(client.services)
    if writer is None or receiver is None:
        raise BedNotConnectedError("bed_missing_service")
    properties = {prop.lower() for prop in writer.properties}
    # The app leaves Android's characteristic write type at its default.
    if "write-without-response" in properties:
        return writer, False
    if "write" in properties:
        return writer, True
    raise BedNotConnectedError("bed_missing_service")


class SialiyController(OreComfortBedController):
    """Use the shared ORE commands only while the selected BLE link is current."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, app=KEESON_VARIANT_SIALIY)
        self._link: _Link | None = None

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({self.control_characteristic_uuid, KEESON_BASE_NOTIFY_CHAR_UUID})

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        writer, response = select_writer(client, session.address)
        self._link = _Link(client, self._coordinator.connection_generation, writer, response)

    def on_disconnect(self) -> None:
        self._link = None

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self._coordinator.controller is self
            and self.client is link.client
            and link.client.is_connected
            and link.generation == self._coordinator.connection_generation
        )

    def _require_link(self) -> _Link:
        if (link := self._link) is None or not self._is_current(link):
            note_frame_skipped()
            raise BedNotConnectedError
        return link

    async def _write_on_link(
        self,
        link: _Link,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        def require_current() -> None:
            if not self._is_current(link):
                note_frame_skipped()
                raise BedNotConnectedError

        require_current()
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=link.response,
            characteristic=link.writer,
            expected_client=link.client,
            before_write=require_current,
            settle_write=True,
            wall_clock_pacing=True,
            write_timeout=WRITE_TIMEOUT,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write_on_link(
            self._require_link(), command, repeat_count, repeat_delay_ms, cancel_event,
        )

    async def _send_single(self, word: int) -> None:
        link = self._require_link()
        await asyncio.sleep(self.profile.tap_wait_ms / 1000)
        await self._write_on_link(link, self._frame(word))

    async def _release_link(self, link: _Link, *, explicit_stop: bool = False) -> None:
        ((wait_ms, word),) = self.profile.release.steps
        assert isinstance(word, int)
        try:
            await asyncio.sleep(wait_ms / 1000)
        finally:
            if self._is_current(link):
                await self._write_on_link(link, self._frame(word), cancel_event=asyncio.Event())
            else:
                note_frame_skipped()
                if explicit_stop:
                    raise BedNotConnectedError("bed_stop_unconfirmed")

    async def _send_release(self) -> None:
        await settled(self._release_link(self._require_link(), explicit_stop=True))

    async def _hold(self, word: int) -> None:
        link = self._require_link()
        repeat_count, repeat_delay_ms = self.motor_pulse_settings()
        repeat_count = self.leased_hold_refreshes(repeat_delay_ms) or repeat_count
        async with self.releasing(lambda: self._release_link(link)):
            await self._write_on_link(link, self._frame(word), repeat_count, repeat_delay_ms)
